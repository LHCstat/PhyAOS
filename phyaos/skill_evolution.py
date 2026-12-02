"""Capture failures, test SKILL.md drafts, and publish reviewed versions."""

from collections.abc import Callable
from contextlib import contextmanager
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import gettempdir
from threading import Event
from time import monotonic
from uuid import uuid4

from .experiment_runner import DockerRunner, ExperimentError, run_program
from .runtime import MAX_TIMEOUT_SECONDS, Runtime, Task, git, git_commit_file, now, remaining_time, write_json


SKILL_FILE = "SKILL.md"
SCHEMA_VERSION = 1


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def valid_name(name: str) -> str:
    if type(name) is not str or len(name) > 64 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
        raise ValueError("Skill name must contain 1–64 lowercase ASCII letters, digits and single hyphens")
    return name


def valid_id(identifier: str, length: int) -> str:
    if type(identifier) is not str or len(identifier) != length or not re.fullmatch("[a-f0-9]+", identifier):
        raise ValueError("Invalid Skill Evolution record ID")
    return identifier


def read_skill(path: Path) -> bytes:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"{path.name} must be a regular file")
    return path.read_bytes()


def validate_skill(source: bytes, expected_name: str) -> str:
    try:
        import yaml
    except ImportError as error:
        raise ValueError("Install the PhyAOS skills extra to validate YAML front matter") from error

    class UniqueLoader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            self.flatten_mapping(node)
            result = {}
            for key_node, value_node in node.value:
                key = self.construct_object(key_node, deep=deep)
                if not isinstance(key, str) or key in result:
                    raise ValueError("Skill front matter requires unique string keys")
                result[key] = self.construct_object(value_node, deep=deep)
            return result

    document = source.decode("utf-8-sig")
    lines = document.splitlines()
    if not lines or lines[0] != "---":
        raise ValueError("SKILL.md must start with YAML front matter")
    try:
        boundary = lines.index("---", 1)
        metadata = yaml.load("\n".join(lines[1:boundary]), Loader=UniqueLoader)
    except (ValueError, yaml.YAMLError, RecursionError) as error:
        raise ValueError(f"Invalid SKILL.md front matter: {error}") from error
    if not isinstance(metadata, dict) or valid_name(metadata.get("name")) != expected_name:
        raise ValueError("SKILL.md name must match the Skill directory")
    description = metadata.get("description")
    if not isinstance(description, str) or not description.strip() or len(description) > 1024:
        raise ValueError("SKILL.md description must contain 1–1024 characters")
    if not any(line.strip() for line in lines[boundary + 1:]):
        raise ValueError("SKILL.md needs instructions after the YAML front matter")
    return document


def load_record(path: Path, key: str, identifier: str) -> dict:
    result = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict) or result.get("schema_version") != SCHEMA_VERSION or result.get(key) != identifier:
        raise ValueError(f"Invalid {key} record")
    return result


def end_time(seconds: float) -> float:
    if not math.isfinite(seconds) or not 0 < seconds <= MAX_TIMEOUT_SECONDS:
        raise ValueError("Timeout must be positive and no longer than 24 hours")
    return monotonic() + seconds


def case_ids(cases) -> set[str]:
    if not isinstance(cases, list) or not cases:
        raise ValueError("Each Skill test split requires a nonempty JSON array")
    if any(not isinstance(case, dict) or type(case.get("id")) is not str or not case["id"].strip()
           for case in cases):
        raise ValueError("Each Skill test case must contain a nonempty string id")
    if any("required" in case and type(case["required"]) is not bool for case in cases):
        raise ValueError("A Skill test case's required flag must be Boolean")
    unique = {case["id"] for case in cases}
    if len(unique) != len(cases):
        raise ValueError("Skill test case IDs must be unique within a split")
    return unique


def evaluate_split(scorer: bytes, baseline: str, candidate: str, cases: list, ids: set[str], split: str,
                   directory: Path, remaining: Callable[[], float], runner: DockerRunner | None) -> dict:
    results = {}
    cancel = Event()
    for version, skill in (("baseline", baseline), ("candidate", candidate)):
        request = {"skill": skill, "cases": cases, "split": split}
        payload, _ = run_program(scorer, "evaluate.py", request, directory / f"{split}-{version}",
                                 remaining, cancel, runner, unique_keys=True)
        passes = payload.get("passes") if isinstance(payload, dict) else None
        if not isinstance(passes, dict) or passes.keys() != ids or any(type(value) is not bool for value in passes.values()):
            raise ExperimentError("Evaluator must emit exactly one Boolean result per supplied case ID")
        results[version] = passes
    old, new = results["baseline"], results["candidate"]
    results["improved"] = sorted(key for key in ids if not old[key] and new[key])
    results["regressed"] = sorted(key for key in ids if old[key] and not new[key])
    results["failed_required"] = sorted(case["id"] for case in cases if case.get("required") and not new[case["id"]])
    return results


def publish_lock(path: Path, *, blocking: bool = False):
    key = digest(os.path.normcase(str(path.resolve())).encode("utf-8"))
    lock_path = Path(gettempdir()) / f"phyaos-skill-{key}.lock"
    return file_lock(lock_path, blocking=blocking, record="Skill record")


@contextmanager
def file_lock(lock_path: Path, *, blocking: bool = False, record: str = "Record"):
    with lock_path.open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
                fcntl.flock(stream.fileno(), flags)
        except OSError as error:
            raise OSError(f"{record} is locked by another process") from error
        yield


def replace_skill(path: Path, candidate: bytes, expected: str) -> None:
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temp.write_bytes(candidate)
        temp.chmod(stat.S_IMODE(path.stat().st_mode))
        if digest(read_skill(path)) != expected:
            raise ValueError("Target Skill has changed since the draft was created")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class SkillEvolution:
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir.resolve()
        self.root = self.state_dir / "skills"

    def capture(self, name: str, evidence: str) -> dict:
        name = valid_name(name)
        evidence = evidence.strip()
        if not evidence:
            raise ValueError("Failure evidence must be nonempty")
        identifier = digest((name + "\0" + evidence).encode("utf-8"))
        path = self.root / "cases" / name / f"{identifier}.json"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with publish_lock(path, blocking=True):
            if path.exists():
                return load_record(path, "case_id", identifier)
            record = {"schema_version": SCHEMA_VERSION, "case_id": identifier,
                      "name": name, "evidence": evidence, "captured_at": now()}
            write_json(path, record)
            return record

    def propose(self, directory: Path, failures: tuple[str, ...], backend: str, timeout: float = 120) -> dict:
        if not failures or len(set(failures)) != len(failures):
            raise ValueError("Supply at least one unique captured failure ID")
        directory = directory.resolve(strict=True)
        name = valid_name(directory.name)
        target = directory / SKILL_FILE
        baseline = read_skill(target)
        validate_skill(baseline, name)
        evidence = [
            load_record(self.root / "cases" / name / f"{valid_id(key, 64)}.json", "case_id", key)["evidence"]
            for key in failures
        ]
        prompt = (
            f"Revise the {name} Agent Skill. Change only SKILL.md. Keep its name and valid YAML front matter. "
            "Use the following captured failures as evidence. Identify their cause and generalize a remedy "
            "without removing unrelated existing instructions. Briefly describe the cause and changes.\n\n"
            + "\n\n".join(f"Failure {i}\n{text}" for i, text in enumerate(evidence, 1))
        )
        deadline = end_time(timeout)
        identifier = uuid4().hex
        folder = self.root / "drafts" / identifier
        repo = folder / "versions"
        repo.mkdir(mode=0o700, parents=True)
        (folder / "baseline.md").write_bytes(baseline)
        record = {
            "schema_version": SCHEMA_VERSION, "draft_id": identifier, "name": name,
            "source": str(target), "case_ids": list(failures), "created_at": now(),
            "status": "running", "base_sha256": digest(baseline), "candidate_sha256": None,
            "agent_run_id": None, "reflection": None, "candidate_path": None, "error": None,
        }
        path = folder / "draft.json"
        write_json(path, record)
        try:
            git(repo, "init", "-q", "--template=", deadline=deadline)
            attributes = repo / ".git" / "info" / "attributes"
            attributes.parent.mkdir(exist_ok=True)
            attributes.write_text(f"{SKILL_FILE} -text !eol !filter !working-tree-encoding -ident\n", encoding="ascii")
            commit = git_commit_file(repo, SKILL_FILE, baseline, "Record original Skill", parent=None, deadline=deadline)
            task = Task(prompt, backend, repo, "workspace-write", remaining_time(timeout, deadline))
            result = Runtime(self.state_dir).run(task, base_commit=commit, deadline=deadline)
            record.update(agent_run_id=result.run_id, reflection=result.response, error=result.error, status=result.status)
            if result.status == "succeeded":
                candidate = read_skill(Path(result.worktree) / SKILL_FILE)
                validate_skill(candidate, name)
                if candidate == baseline:
                    raise ValueError("The Agent returned the original Skill without changes")
                draft_path = folder / "candidate.md"
                draft_path.write_bytes(candidate)
                record.update(status="drafted", candidate_sha256=digest(candidate), candidate_path=str(draft_path))
        except KeyboardInterrupt:
            record.update(status="interrupted", error="Interrupted by the operator")
        except (TimeoutError, subprocess.TimeoutExpired) as error:
            record.update(status="timed_out", error=str(error))
        except (ValueError, OSError) as error:
            record.update(status="failed", error=str(error))
        record["finished_at"] = now()
        write_json(path, record)
        return record

    def _draft(self, identifier: str):
        folder = self.root / "drafts" / valid_id(identifier, 32)
        record = load_record(folder / "draft.json", "draft_id", identifier)
        if record.get("status") != "drafted":
            raise ValueError("A completed draft is required")
        baseline = (folder / "baseline.md").read_bytes()
        candidate = (folder / "candidate.md").read_bytes()
        if digest(baseline) != record.get("base_sha256") or digest(candidate) != record.get("candidate_sha256"):
            raise ValueError("Stored draft or baseline no longer matches its recorded hash")
        return record, baseline, candidate

    def _draft_lock_path(self, identifier: str) -> Path:
        return self.root / "drafts" / valid_id(identifier, 32) / "draft.json"

    def _require_latest_evaluation(self, evaluation: dict) -> None:
        version_keys = ("draft_id", "base_sha256", "candidate_sha256")
        selected_order = (evaluation["finished_at"], evaluation["evaluation_id"])
        for path in (self.root / "evaluations").glob("*/evaluation.json"):
            try:
                other = load_record(path, "evaluation_id", path.parent.name)
            except (FileNotFoundError, ValueError):
                continue
            if other.get("status") not in {"qualified", "rejected"}:
                continue
            if not all(other.get(key) == evaluation[key] for key in version_keys):
                continue
            if (other["finished_at"], other["evaluation_id"]) > selected_order:
                raise ValueError("Publication requires the latest completed evaluation of this draft")

    def evaluate(self, identifier: str, evaluator: Path, train: list, holdout: list, timeout: float = 120,
                 *, container_image: str | None = None) -> dict:
        draft, baseline, candidate = self._draft(identifier)
        train_ids, holdout_ids = case_ids(train), case_ids(holdout)
        if train_ids & holdout_ids:
            raise ValueError("Train and holdout Skill test IDs must be disjoint")
        scorer = evaluator.read_bytes()
        deadline = end_time(timeout)

        def remaining():
            return remaining_time(timeout, deadline)

        evaluation_id = uuid4().hex
        folder = self.root / "evaluations" / evaluation_id
        folder.mkdir(mode=0o700, parents=True)
        receipt_path = folder / "evaluation.json"
        record = {
            "schema_version": SCHEMA_VERSION, "evaluation_id": evaluation_id, "draft_id": identifier,
            "name": draft["name"], "base_sha256": draft["base_sha256"], "candidate_sha256": draft["candidate_sha256"],
            "evaluator_sha256": digest(scorer),
            "train_sha256": digest(json.dumps(train, sort_keys=True, allow_nan=False).encode("utf-8")),
            "holdout_sha256": digest(json.dumps(holdout, sort_keys=True, allow_nan=False).encode("utf-8")),
            "execution": {"mode": "docker" if container_image is not None else "local", "image_id": None},
            "status": "running", "train": None, "holdout": None, "error": None, "started_at": now(),
        }
        write_json(receipt_path, record)
        try:
            runner = DockerRunner.resolve(container_image, remaining) if container_image is not None else None
            if runner is not None:
                record["execution"]["image_id"] = runner.image_id
            baseline_text, candidate_text = baseline.decode("utf-8-sig"), candidate.decode("utf-8-sig")
            training = evaluate_split(scorer, baseline_text, candidate_text, train, train_ids, "train",
                                      folder, remaining, runner)
            record["train"] = training
            validation = evaluate_split(scorer, baseline_text, candidate_text, holdout, holdout_ids, "holdout",
                                        folder, remaining, runner)
            record["holdout"] = validation
            remaining()
            improved = bool(training["improved"])
            regressed = bool(training["regressed"] or validation["regressed"])
            failed_required = bool(training["failed_required"] or validation["failed_required"])
            record["status"] = "qualified" if improved and not regressed and not failed_required else "rejected"
        except KeyboardInterrupt:
            record.update(status="interrupted", error="Interrupted by the operator")
        except (TimeoutError, subprocess.TimeoutExpired) as error:
            record.update(status="timed_out", error=str(error))
        except (OSError, ValueError) as error:
            expired = isinstance(error, ExperimentError) and monotonic() >= deadline
            record.update(status="timed_out" if expired else "failed", error=str(error))
        with publish_lock(self._draft_lock_path(identifier), blocking=True):
            record["finished_at"] = now()
            write_json(receipt_path, record)
        return record

    def publish(self, evaluation_id: str, reviewed_by: str) -> dict:
        reviewer = reviewed_by.strip()
        if not reviewer:
            raise ValueError("Publication requires an explicit reviewer name")
        evaluation_id = valid_id(evaluation_id, 32)
        evaluation = load_record(self.root / "evaluations" / evaluation_id / "evaluation.json",
                                 "evaluation_id", evaluation_id)
        if evaluation.get("status") != "qualified":
            raise ValueError("Publication requires a qualified evaluation")
        draft, _, candidate = self._draft(evaluation["draft_id"])
        for key in ("name", "base_sha256", "candidate_sha256"):
            if draft[key] != evaluation.get(key):
                raise ValueError("Evaluation does not match the selected draft")
        target = Path(draft["source"])
        if target.name != SKILL_FILE or target.parent.resolve(strict=True) != target.parent:
            raise ValueError("The captured Skill path has changed")
        validate_skill(candidate, target.parent.name)
        directory = self.root / "releases"
        directory.mkdir(exist_ok=True)
        receipt_path = directory / f"{evaluation_id}.json"
        with publish_lock(self._draft_lock_path(draft["draft_id"]), blocking=True), publish_lock(target):
            current = digest(read_skill(target))
            expected, selected = draft["base_sha256"], draft["candidate_sha256"]
            has_receipt = receipt_path.exists()
            if has_receipt:
                record = load_record(receipt_path, "evaluation_id", evaluation_id)
                if (record["base_sha256"] != expected or record["candidate_sha256"] != selected
                        or record["target"] != str(target) or record["status"] not in ("pending", "published")):
                    raise ValueError("Stored release receipt does not match the target and evaluation")
                if record["reviewed_by"] != reviewer:
                    raise ValueError("A different reviewer is already recorded for this release")
                if record["status"] == "published":
                    if current != selected:
                        raise ValueError("The published Skill has changed")
                    return record
            else:
                if current != expected:
                    raise ValueError("Target Skill has changed since the draft was created")
                record = {
                    "schema_version": SCHEMA_VERSION, "evaluation_id": evaluation_id,
                    "draft_id": draft["draft_id"], "name": draft["name"], "target": str(target),
                    "base_sha256": expected, "candidate_sha256": selected,
                    "reviewed_by": reviewer, "reviewed_at": now(), "status": "pending",
                }
            if current != selected:
                self._require_latest_evaluation(evaluation)
                if not has_receipt:
                    write_json(receipt_path, record)
                replace_skill(target, candidate, expected)
            record.update(status="published", published_at=now())
            write_json(receipt_path, record)
            return record
