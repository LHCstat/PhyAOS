"""A bounded, single-file experiment loop with independent JSON scoring."""

from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from .backends import ADAPTERS, finite_float
from .runtime import MAX_TIMEOUT_SECONDS, Runtime, Task, execute, git, git_bytes, now, remaining_time, write_json


EXPERIMENT = "experiment.py"
MAX_OUTPUT_BYTES = 5 * 1024 * 1024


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

    def __post_init__(self):
        if self.backend not in ADAPTERS or self.direction not in ("min", "max"):
            raise ValueError("Unknown backend or score direction")
        if self.iterations < 1:
            raise ValueError("At least one iteration is required")
        if self.experiment.is_absolute() or self.experiment.anchor or ".." in self.experiment.parts:
            raise ValueError("Experiment path must be relative to the source repository")
        if not math.isfinite(self.min_improvement) or self.min_improvement < 0:
            raise ValueError("Minimum improvement must be finite and nonnegative")
        for value in (self.budget_seconds, self.step_timeout_seconds):
            if not math.isfinite(value) or not 0 < value <= MAX_TIMEOUT_SECONDS:
                raise ValueError("Time budgets must be positive and no longer than 24 hours")


class ExperimentError(ValueError):
    """The candidate or evaluator could not produce a usable result."""


def load_json(source: str):
    return json.loads(source, parse_float=finite_float, parse_constant=finite_float)


def improvement(candidate: float, reference: float, direction: str) -> float:
    return reference - candidate if direction == "min" else candidate - reference


def json_digest(value) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(canonical.encode("utf-8")).hexdigest()


class Budget:
    def __init__(self, config: LabConfig):
        self.deadline = monotonic() + config.budget_seconds
        self.limit = config.step_timeout_seconds

    def remaining(self) -> float:
        return remaining_time(self.limit, self.deadline)


def run_program(source: bytes, filename: str, request, logs: Path, budget: Budget):
    logs.mkdir(parents=True)
    with TemporaryDirectory(dir=logs) as directory:
        sandbox = Path(directory)
        (sandbox / filename).write_bytes(source)
        start = monotonic()
        try:
            status = execute([sys.executable, "-I", filename], json.dumps(request, allow_nan=False),
                             sandbox, logs, budget.remaining())
        except subprocess.TimeoutExpired as error:
            raise ExperimentError(f"{filename} exceeded its time limit") from error
        elapsed = monotonic() - start
    if status:
        raise ExperimentError(f"{filename} exited with code {status}")
    try:
        output = logs / "stdout.log"
        if output.stat().st_size > MAX_OUTPUT_BYTES:
            raise ExperimentError(f"{filename} emitted more than 5 MiB")
        return load_json(output.read_text(encoding="utf-8-sig")), elapsed
    except (UnicodeError, RecursionError, json.JSONDecodeError) as error:
        raise ExperimentError(f"{filename} must emit one JSON value") from error
    except ValueError as error:
        if isinstance(error, ExperimentError):
            raise
        raise ExperimentError(f"{filename} emitted a nonfinite value") from error


def score_candidate(source: bytes, scorer: bytes, cases, split: str, logs: Path, budget: Budget) -> dict:
    predictions, elapsed = run_program(source, EXPERIMENT, cases, logs / "experiment", budget)
    request = {"cases": cases, "predictions": predictions, "split": split, "elapsed_seconds": elapsed}
    result, _ = run_program(scorer, "evaluate.py", request, logs / "evaluator", budget)
    if not isinstance(result, dict):
        raise ExperimentError("evaluate.py must emit an object")
    score = result.get("score")
    metrics = result.get("metrics", {})
    if type(score) not in (int, float) or not -sys.float_info.max <= score <= sys.float_info.max:
        raise ExperimentError("evaluate.py must emit a finite numeric score")
    if not isinstance(metrics, dict):
        raise ExperimentError("evaluate.py metrics must be an object")
    return {"score": score, "metrics": metrics, "elapsed_seconds": elapsed}


def record_commit(repo: Path, source: bytes, label: str, *, deadline: float | None = None) -> str:
    (repo / EXPERIMENT).write_bytes(source)
    blob_id = git(repo, "hash-object", "-w", "--no-filters", "--", EXPERIMENT, deadline=deadline)
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob_id},{EXPERIMENT}", deadline=deadline)
    git(repo, "-c", "user.name=PhyAOS", "-c", "user.email=phyaos@example.invalid",
        "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={repo / 'disabled-hooks'}",
        "commit", "-qm", label, deadline=deadline)
    return git(repo, "rev-parse", "HEAD", deadline=deadline)


class Lab:
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir.resolve()

    def optimize(self, config: LabConfig, problem: str, train_cases, holdout_cases=None) -> dict:
        if not problem.strip():
            raise ValueError("The research problem must be nonempty")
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
            "problem_sha256": sha256(problem.encode("utf-8")).hexdigest(),
            "train_cases_sha256": json_digest(train_cases),
            "holdout_cases_sha256": json_digest(holdout_cases) if holdout_cases is not None else None,
            "directory": str(directory), "attempts": [],
            "baseline": None, "selected": None, "holdout": None, "error": None,
        }
        write_json(report_path, report)
        selected_source = original
        try:
            git(proposal_repo, "init", "-q", "--template=", deadline=budget.deadline)
            git(proposal_repo, "config", "core.autocrlf", "false", deadline=budget.deadline)
            attributes = proposal_repo / ".git" / "info" / "attributes"
            attributes.parent.mkdir(parents=True, exist_ok=True)
            attributes.write_text(f"{EXPERIMENT} -text !eol !filter !working-tree-encoding -ident\n",
                                  encoding="ascii")
            baseline_commit = record_commit(proposal_repo, original, "Record original experiment",
                                            deadline=budget.deadline)
            training_score = score_candidate(original, scorer, train_cases, "train",
                                             directory / "baseline", budget)
            baseline = {"commit": baseline_commit, **training_score}
            report["baseline"] = report["selected"] = baseline
            write_json(report_path, report)
            for number in range(1, config.iterations + 1):
                reference = report["selected"]
                outcome, candidate = self._trial(
                    runtime, proposal_repo, config, problem, reference, selected_source,
                    scorer, train_cases, directory / f"attempt-{number}", budget, report["attempts"],
                )
                report["attempts"].append({"number": number, **outcome})
                if outcome["decision"] == "accepted":
                    report["selected"] = outcome["candidate"]
                    selected_source = candidate
                if outcome["agent_status"] == "unavailable":
                    report.update(status="unavailable", error=outcome["error"])
                    break
                write_json(report_path, report)
            if report["status"] == "running":
                budget.remaining()
                if all(attempt["decision"] == "agent_failed" for attempt in report["attempts"]):
                    report.update(status="failed", error="Every agent attempt failed")
            if report["status"] == "running" and holdout_cases is not None:
                holdout_base = score_candidate(original, scorer, holdout_cases, "holdout",
                                               directory / "holdout-baseline", budget)
                holdout_pick = holdout_base
                candidate_error = None
                if report["selected"]["commit"] != baseline_commit:
                    try:
                        holdout_pick = score_candidate(selected_source, scorer, holdout_cases, "holdout",
                                                       directory / "holdout-candidate", budget)
                    except ExperimentError as error:
                        holdout_pick = None
                        candidate_error = str(error)
                regressed = holdout_pick is not None and improvement(
                    holdout_pick["score"], holdout_base["score"], config.direction
                ) < 0
                fallback = regressed or candidate_error is not None
                if fallback:
                    selected_source = original
                    report["selected"] = baseline
                report["holdout"] = {
                    "baseline": holdout_base, "candidate": holdout_pick, "regressed": regressed,
                    "candidate_error": candidate_error,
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
            report.update(status="failed", error=str(error))
        if report["status"] == "completed":
            (directory / "best_experiment.py").write_bytes(selected_source)
        report["finished_at"] = now()
        write_json(report_path, report)
        return report

    def _trial(self, runtime, repo, config, problem, reference, reference_source,
               scorer, cases, logs, budget, history):
        previous_trials = [
            {"number": entry["number"], "decision": entry["decision"],
             "score": entry["candidate"]["score"] if entry["candidate"] else None}
            for entry in history[-5:]
        ]
        prompt = (
            f"{problem.strip()}\n\nModify only the root {EXPERIMENT}. "
            "Keep it a standalone Python script that reads one JSON value from stdin "
            "and outputs one JSON value on stdout. Do not change the input/output protocol.\n"
            f"Scoring is independent. Direction: {config.direction}. "
            f"Current training score: {reference['score']}. "
            f"Current metrics: {json.dumps(reference['metrics'], ensure_ascii=True)}.\n"
            f"Previous training trials: {json.dumps(previous_trials)}.\n"
            "Leave the proposed change in the worktree and briefly describe it.\n"
        )
        task = Task(prompt, config.backend, repo, "workspace-write", budget.remaining())
        result = runtime.run(task, base_commit=reference["commit"], deadline=budget.deadline)
        outcome = {"agent_run_id": result.run_id, "agent_status": result.status,
                   "base_commit": reference["commit"],
                   "decision": "agent_failed", "error": result.error, "candidate": None}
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
            score = score_candidate(source, scorer, cases, "train", logs, budget)
        except (ExperimentError, FileNotFoundError) as error:
            outcome.update(decision="evaluation_failed", error=str(error))
            return outcome, reference_source
        delta = improvement(score["score"], reference["score"], config.direction)
        outcome.update(decision="rejected", candidate={"commit": None, **score})
        if delta > 0 and delta >= config.min_improvement:
            commit = record_commit(repo, source, f"Accept training score {score['score']}",
                                   deadline=budget.deadline)
            outcome.update(decision="accepted", candidate={"commit": commit, **score})
        return outcome, source
