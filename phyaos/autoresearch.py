"""A bounded, single-file experiment loop with independent JSON scoring."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from functools import partial
from hashlib import sha256
import json
import math
from pathlib import Path
import stat
import subprocess
import sys
from threading import Event
from time import monotonic
from uuid import uuid4

from .backends import ADAPTERS
from .experiment_runner import DockerRunner, ExperimentError, run_program
from .runtime import MAX_TIMEOUT_SECONDS, Runtime, Task, git, git_bytes, git_commit_file, now, remaining_time, write_json


EXPERIMENT = "experiment.py"


@dataclass(frozen=True)
class MetricGuard:
    name: str
    direction: str
    max_regression: float = 0

    def __post_init__(self):
        if not self.name.strip() or self.direction not in ("min", "max"):
            raise ValueError("Guard requires a metric name and min or max")
        if not math.isfinite(self.max_regression) or self.max_regression < 0:
            raise ValueError("Guard regression allowance must be finite and nonnegative")

    @classmethod
    def parse(cls, value: str):
        pieces = value.split(":")
        if len(pieces) == 2:
            return cls(*pieces)
        if len(pieces) == 3:
            return cls(*pieces[:2], float(pieces[2]))
        raise ValueError("Expected METRIC:min|max[:MAX_REGRESSION]")


@dataclass(frozen=True)
class LabConfig:
    repo: Path
    evaluator: Path
    backend: str
    experiment: Path = Path(EXPERIMENT)
    iterations: int = 3
    direction: str = "min"
    min_improvement: float = 0
    budget_seconds: float = 300
    step_timeout_seconds: float = 90
    jobs: int = 1
    guards: tuple[MetricGuard, ...] = ()
    container_image: str | None = None
    case_inputs_only: bool = False

    def __post_init__(self):
        if self.backend not in ADAPTERS or self.direction not in ("min", "max"):
            raise ValueError("Unknown backend or score direction")
        if self.iterations < 1 or self.jobs < 1:
            raise ValueError("Iteration and job counts must be positive")
        if len({guard.name for guard in self.guards}) != len(self.guards):
            raise ValueError("Guard metric names must be unique")
        if self.experiment.is_absolute() or self.experiment.anchor or ".." in self.experiment.parts:
            raise ValueError("Experiment path must be relative to the source repository")
        if not math.isfinite(self.min_improvement) or self.min_improvement < 0:
            raise ValueError("Minimum improvement must be finite and nonnegative")
        for value in (self.budget_seconds, self.step_timeout_seconds):
            if not math.isfinite(value) or not 0 < value <= MAX_TIMEOUT_SECONDS:
                raise ValueError("Time budgets must be positive and no longer than 24 hours")


def improvement(candidate: float, reference: float, direction: str) -> float:
    return reference - candidate if direction == "min" else candidate - reference


def numeric_score(value) -> bool:
    return type(value) in (int, float) and -sys.float_info.max <= value <= sys.float_info.max


def guard_violations(baseline: dict, candidate: dict, guards: tuple[MetricGuard, ...]) -> list[str]:
    violations = []
    for guard in guards:
        original = baseline["metrics"].get(guard.name)
        current = candidate["metrics"].get(guard.name)
        if not numeric_score(original) or not numeric_score(current):
            raise ExperimentError(f"Evaluator must provide finite numeric metric {guard.name!r}")
        if improvement(current, original, guard.direction) < -guard.max_regression:
            violations.append(guard.name)
    return violations


def json_digest(value) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(canonical.encode("utf-8")).hexdigest()


def validate_labeled_cases(cases, split: str) -> None:
    if not isinstance(cases, dict) or "inputs" not in cases or "targets" not in cases:
        raise ValueError(f"{split} cases must be a JSON object with 'inputs' and 'targets' keys "
                         "in case-inputs-only mode")


class Budget:
    def __init__(self, config: LabConfig):
        self.deadline = monotonic() + config.budget_seconds
        self.limit = config.step_timeout_seconds
        self.cancel = Event()

    def remaining(self) -> float:
        if self.cancel.is_set():
            raise KeyboardInterrupt
        return remaining_time(self.limit, self.deadline)


def score_candidate(source: bytes, scorer: bytes, cases, split: str, logs: Path,
                    budget: Budget, runner: DockerRunner | None, *, case_inputs_only: bool = False) -> dict:
    return evaluate_candidate(source, scorer, cases, split, logs, runner, remaining=budget.remaining,
                              cancel=budget.cancel, case_inputs_only=case_inputs_only)


def evaluate_candidate(source: bytes, scorer: bytes, cases, split: str, logs: Path,
                       runner: DockerRunner | None, *, remaining, cancel: Event,
                       case_inputs_only: bool = False) -> dict:
    inputs = cases["inputs"] if case_inputs_only else cases
    predictions, elapsed = run_program(source, EXPERIMENT, inputs, logs / "experiment",
                                       remaining, cancel, runner)
    request = {"cases": cases, "predictions": predictions, "split": split, "elapsed_seconds": elapsed}
    result, _ = run_program(scorer, "evaluate.py", request, logs / "evaluator",
                            remaining, cancel, runner)
    if not isinstance(result, dict):
        raise ExperimentError("evaluate.py must emit an object")
    score = result.get("score")
    metrics = result.get("metrics", {})
    if not numeric_score(score):
        raise ExperimentError("evaluate.py must emit a finite numeric score")
    if not isinstance(metrics, dict):
        raise ExperimentError("evaluate.py metrics must be an object")
    return {"score": score, "metrics": metrics, "elapsed_seconds": elapsed}


def record_commit(repo: Path, source: bytes, label: str, *, parent: str | None,
                  deadline: float | None = None) -> str:
    return git_commit_file(repo, EXPERIMENT, source, label, parent=parent, deadline=deadline)


def execute_batch(numbers: range, trial, budget: Budget, completed: dict):
    if len(numbers) == 1:
        return [trial(numbers.start)]
    futures = {}
    try:
        with ThreadPoolExecutor(max_workers=len(numbers)) as pool:
            try:
                for number in numbers:
                    futures[pool.submit(trial, number)] = number
                for future in as_completed(futures):
                    completed[futures[future]] = future.result()
            except BaseException:
                budget.cancel.set()
                for future in futures:
                    future.cancel()
                raise
    except BaseException:
        for future, number in futures.items():
            if future.done() and not future.cancelled() and future.exception() is None:
                completed[number] = future.result()
        raise
    return [completed[number] for number in numbers]


class Lab:
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir.resolve()

    def optimize(self, config: LabConfig, problem: str, train_cases, holdout_cases=None) -> dict:
        if not problem.strip():
            raise ValueError("The research problem must be nonempty")
        if config.case_inputs_only:
            validate_labeled_cases(train_cases, "train")
            if holdout_cases is not None:
                validate_labeled_cases(holdout_cases, "holdout")
        source_repo = Path(git(config.repo.resolve(strict=True), "rev-parse", "--show-toplevel"))
        source_commit = git(source_repo, "rev-parse", "--verify", "HEAD^{commit}")
        experiment = config.experiment.as_posix()
        tree_entry = git(source_repo, "ls-tree", source_commit, "--", f":(top,literal){experiment}")
        if tree_entry.split(" ", 1)[0] not in ("100644", "100755"):
            raise ValueError(f"Source commit must track a regular file at {experiment}")
        original = git_bytes(source_repo, "cat-file", "blob", f"{source_commit}:{experiment}")
        scorer = config.evaluator.read_bytes()
        budget = Budget(config)

        lab_id = uuid4().hex
        directory = self.state_dir / "labs" / lab_id
        directory.mkdir(mode=0o700, parents=True)
        report_path = directory / "report.json"
        proposal_repo = directory / "versions"
        proposal_repo.mkdir()
        runtime = Runtime(self.state_dir)
        report = {
            "schema_version": 1, "lab_id": lab_id, "status": "running",
            "started_at": now(), "source_commit": source_commit, "backend": config.backend,
            "source_experiment": experiment,
            "direction": config.direction, "min_improvement": config.min_improvement,
            "budget_seconds": config.budget_seconds, "step_timeout_seconds": config.step_timeout_seconds,
            "iterations": config.iterations, "evaluator_sha256": sha256(scorer).hexdigest(),
            "jobs": config.jobs, "guards": [asdict(guard) for guard in config.guards],
            "execution": {"mode": "docker" if config.container_image is not None else "local",
                          "image": config.container_image, "image_id": None},
            "problem_sha256": sha256(problem.encode("utf-8")).hexdigest(),
            "train_cases_sha256": json_digest(train_cases),
            "holdout_cases_sha256": json_digest(holdout_cases) if holdout_cases is not None else None,
            "directory": str(directory), "attempts": [],
            "baseline": None, "selected": None, "holdout": None, "error": None,
        }
        if config.case_inputs_only:
            report["case_inputs_only"] = True
        write_json(report_path, report)
        selected_source = original
        try:
            runner = None
            if config.container_image is not None:
                runner = DockerRunner.resolve(config.container_image, budget.remaining)
                report["execution"]["image_id"] = runner.image_id
            git(proposal_repo, "init", "-q", "--template=", deadline=budget.deadline)
            git(proposal_repo, "config", "core.autocrlf", "false", deadline=budget.deadline)
            attributes = proposal_repo / ".git" / "info" / "attributes"
            attributes.parent.mkdir(parents=True, exist_ok=True)
            attributes.write_text(f"{EXPERIMENT} -text !eol !filter !working-tree-encoding -ident\n",
                                  encoding="ascii")
            baseline_commit = record_commit(proposal_repo, original, "Record original experiment",
                                            parent=None, deadline=budget.deadline)
            training_score = score_candidate(original, scorer, train_cases, "train",
                                             directory / "baseline", budget, runner,
                                             case_inputs_only=config.case_inputs_only)
            baseline = {"commit": baseline_commit, **training_score}
            report["baseline"] = report["selected"] = baseline
            guard_violations(baseline, baseline, config.guards)
            write_json(report_path, report)
            for start in range(1, config.iterations + 1, config.jobs):
                numbers = range(start, min(start + config.jobs, config.iterations + 1))
                reference = report["selected"]
                trial = partial(
                    self._trial, runtime, proposal_repo, config, problem, baseline, reference,
                    selected_source, scorer, train_cases, directory, budget, runner, report["attempts"],
                )
                completed = {}
                try:
                    batch = execute_batch(numbers, trial, budget, completed)
                except BaseException:
                    for number in sorted(completed):
                        outcome, _ = completed[number]
                        if outcome["decision"] == "eligible":
                            outcome["decision"] = "batch_aborted"
                        report["attempts"].append(outcome)
                    raise
                report["attempts"].extend(outcome for outcome, _ in batch)
                eligible = [(outcome, source) for outcome, source in batch if outcome["decision"] == "eligible"]
                if eligible:
                    for outcome, _ in eligible:
                        outcome["decision"] = "superseded"
                    sign = 1 if config.direction == "max" else -1
                    winner, source = max(eligible, key=lambda entry: sign * entry[0]["candidate"]["score"])
                    score = winner["candidate"]["score"]
                    winner["decision"] = "promotion_failed"
                    commit = record_commit(proposal_repo, source, f"Accept training score {score}",
                                           parent=reference["commit"], deadline=budget.deadline)
                    winner["decision"] = "accepted"
                    winner["candidate"]["commit"] = commit
                    report["selected"] = winner["candidate"]
                    selected_source = source
                if all(outcome["agent_status"] == "unavailable" for outcome, _ in batch):
                    report.update(status="unavailable", error=batch[0][0]["error"])
                    break
                write_json(report_path, report)
            if report["status"] == "running":
                budget.remaining()
                if all(attempt["decision"] == "agent_failed" for attempt in report["attempts"]):
                    report.update(status="failed", error="Every agent attempt failed")
            if report["status"] == "running" and holdout_cases is not None:
                holdout_base = score_candidate(original, scorer, holdout_cases, "holdout",
                                               directory / "holdout-baseline", budget, runner,
                                               case_inputs_only=config.case_inputs_only)
                guard_violations(holdout_base, holdout_base, config.guards)
                holdout_pick = holdout_base
                candidate_error = None
                violations = []
                if report["selected"]["commit"] != baseline_commit:
                    try:
                        holdout_pick = score_candidate(selected_source, scorer, holdout_cases, "holdout",
                                                       directory / "holdout-candidate", budget, runner,
                                                       case_inputs_only=config.case_inputs_only)
                        violations = guard_violations(holdout_base, holdout_pick, config.guards)
                    except ExperimentError as error:
                        holdout_pick = None
                        candidate_error = str(error)
                regressed = holdout_pick is not None and improvement(
                    holdout_pick["score"], holdout_base["score"], config.direction
                ) < 0
                fallback = regressed or candidate_error is not None or bool(violations)
                if fallback:
                    selected_source = original
                    report["selected"] = baseline
                report["holdout"] = {
                    "baseline": holdout_base, "candidate": holdout_pick, "regressed": regressed,
                    "candidate_error": candidate_error,
                    "guard_violations": violations,
                    "selected": holdout_base if fallback else holdout_pick,
                }
            if report["status"] == "running":
                budget.remaining()
                report["status"] = "completed"
        except TimeoutError as error:
            report.update(status="timed_out", error=str(error))
        except KeyboardInterrupt:
            report.update(status="interrupted", error="Interrupted by the operator")
        except subprocess.TimeoutExpired as error:
            status = "timed_out" if monotonic() >= budget.deadline else "failed"
            report.update(status=status, error=str(error))
        except (OSError, ValueError) as error:
            expired = isinstance(error, ExperimentError) and monotonic() >= budget.deadline
            report.update(status="timed_out" if expired else "failed", error=str(error))
        if report["status"] == "completed":
            (directory / "best_experiment.py").write_bytes(selected_source)
        report["finished_at"] = now()
        write_json(report_path, report)
        return report

    def _trial(self, runtime, repo, config, problem, baseline, reference, reference_source,
               scorer, cases, directory, budget, runner, history, number):
        previous_trials = [
            {"number": entry["number"], "decision": entry["decision"],
             "score": entry["candidate"]["score"] if entry["candidate"] else None}
            for entry in history[-5:]
        ]
        prompt = (
            f"{problem.strip()}\n\nModify only the root {EXPERIMENT}. "
            "Keep it a standalone Python script that reads one JSON value from stdin "
            "and outputs one JSON value on stdout. Do not change the input/output protocol.\n"
            f"Candidate {number} of {config.iterations}. Explore an independent approach.\n"
            f"Scoring is independent. Direction: {config.direction}. "
            f"Current training score: {reference['score']}. "
            f"Current metrics: {json.dumps(reference['metrics'], ensure_ascii=True)}.\n"
            f"Metric guards relative to the original: {json.dumps([asdict(g) for g in config.guards])}.\n"
            f"Previous training trials: {json.dumps(previous_trials)}.\n"
            "Leave the proposed change in the worktree and briefly describe it.\n"
        )
        task = Task(prompt, config.backend, repo, "workspace-write", budget.remaining())
        result = runtime.run(task, base_commit=reference["commit"], deadline=budget.deadline,
                             cancel=budget.cancel)
        outcome = {"number": number, "agent_run_id": result.run_id, "agent_status": result.status,
                   "base_commit": reference["commit"],
                   "decision": "agent_failed", "error": result.error, "candidate": None,
                   "guard_violations": []}
        if result.status == "interrupted":
            raise KeyboardInterrupt
        if result.status != "succeeded":
            return outcome, reference_source

        candidate_path = Path(result.worktree) / EXPERIMENT
        try:
            if not stat.S_ISREG(candidate_path.lstat().st_mode):
                raise ExperimentError(f"Candidate {EXPERIMENT} must be a regular file")
            source = candidate_path.read_bytes()
            if source == reference_source:
                outcome["decision"] = "unchanged"
                return outcome, reference_source
            outcome["candidate_sha256"] = sha256(source).hexdigest()
            score = score_candidate(source, scorer, cases, "train",
                                    directory / f"attempt-{number}", budget, runner,
                                    case_inputs_only=config.case_inputs_only)
            outcome["guard_violations"] = guard_violations(baseline, score, config.guards)
        except (ExperimentError, FileNotFoundError) as error:
            outcome.update(decision="evaluation_failed", error=str(error))
            return outcome, reference_source
        delta = improvement(score["score"], reference["score"], config.direction)
        outcome.update(decision="rejected", candidate={"commit": None, **score})
        if delta > 0 and delta >= config.min_improvement and not outcome["guard_violations"]:
            outcome["decision"] = "eligible"
        return outcome, source
