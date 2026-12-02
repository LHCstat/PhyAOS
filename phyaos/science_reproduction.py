"""Run a paper reproduction with separately generated and evaluated evidence."""

from hashlib import sha256
import math
from pathlib import Path, PurePosixPath
import re
import subprocess
from threading import Event
from uuid import uuid4

from .autoresearch import json_digest
from .backends import ADAPTERS
from .experiment_runner import ExperimentError, load_json, run_program
from .runtime import MAX_TIMEOUT_SECONDS, Runtime, Task, git, git_commit_file, now, write_json


FHS_PAPER = "https://arxiv.org/html/cond-mat/0503172v2"
SOURCE_FILES = {"candidate.py": "fhs_simulation.py", "evaluator.py": "fhs_evaluator.py"}
REQUIRED_ARTIFACTS = {"study.json", "outcome.json", "report.md", *SOURCE_FILES}
NUMERIC_EVIDENCE = ("study.json", "prediction.json", "evaluation.json", "controls.json", "symbolic.json")
PROCESS_LOGS = {f"{stage}/{name}.log" for stage in ("candidate", "evaluator") for name in ("stdout", "stderr")}


def fhs_study():
    return {
        "schema_version": 1,
        "study": "fhs-2005",
        "title": "Fukui 等人 2005 年 Hofstadter 模型陈数复现",
        "question": "磁通 1/3 时，中间带的离散陈数在论文图 1(a–b) 两张网格上是否一致？",
        "literature": [{
            "title": "Chern Numbers in Discretized Brillouin Zone",
            "url": FHS_PAPER,
            "doi": "10.1143/JPSJ.74.1674",
            "evidence": "Eqs. 7–9, Landau-gauge Hamiltonian, Fig. 1(a–b)",
        }],
        "hypothesis": "两张论文网格均得中间带陈数 −2。增密后最大元胞相位绝对值下降。",
        "falsifier": "任一网格得到不同陈数、规范变换改变场强、独立投影算符无法重算相位。",
        "conventions": {
            "flux": "1/3", "hopping_t": 1, "magnetic_bz": "[0, 2pi/3) × [0, 2pi)",
            "plaquette_order": "+kx, +ky, -kx, -ky", "middle_band_index": 1,
        },
        "cases": [
            {"id": "paper_coarse", "mesh": [3, 9], "variant": "paper"},
            {"id": "paper_fine", "mesh": [9, 27], "variant": "paper"},
            {"id": "pointwise_gauge", "mesh": [3, 9], "variant": "paper", "gauge_seed": 2026},
            {"id": "reversed_boundary", "mesh": [3, 9], "variant": "reversed_boundary"},
            {"id": "atomic_control", "mesh": [3, 9], "variant": "atomic"},
        ],
    }


def file_digest(path):
    with path.open("rb") as stream:
        digest = sha256()
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def load_artifact(path):
    return load_json(path.read_text(encoding="utf-8"), unique_keys=True)


def seal_archive(directory, run_id):
    files = {
        path.relative_to(directory).as_posix(): file_digest(path)
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.name != "manifest.json"
    }
    digest = json_digest(files)
    write_json(directory / "manifest.json", {
        "schema_version": 1, "run_id": run_id, "files": files, "evidence_sha256": digest,
    })
    return digest


def verify_archive(directory: Path):
    """Verify sealed file hashes without rerunning the scientific evaluator."""
    directory = directory.resolve(strict=True)
    manifest = load_artifact(directory / "manifest.json")
    if (not isinstance(manifest, dict) or type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] != 1):
        raise ValueError("Invalid reproduction manifest")
    run_id = manifest.get("run_id")
    files = manifest.get("files")
    if (not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id)
            or not isinstance(files, dict) or not REQUIRED_ARTIFACTS <= files.keys()):
        raise ValueError("Reproduction manifest is missing its run identifier or required evidence")
    if json_digest(files) != manifest.get("evidence_sha256"):
        raise ValueError("Digest mismatch in reproduction manifest")
    for relative, expected in files.items():
        name = PurePosixPath(relative)
        if (name.is_absolute() or not name.parts or name.as_posix() != relative
                or ".." in name.parts or "\\" in relative or ":" in relative
                or name.name == "manifest.json"):
            raise ValueError(f"Invalid evidence path {relative!r}")
        candidate = directory.joinpath(*name.parts)
        if not candidate.resolve().is_relative_to(directory):
            raise ValueError(f"Evidence path is outside the archive: {relative!r}")
        if not candidate.is_file() or file_digest(candidate) != expected:
            raise ValueError(f"Digest mismatch for {relative}")
    return manifest


def verify_reproduction(directory: Path):
    directory = directory.resolve(strict=True)
    manifest = verify_archive(directory)
    run_id, files = manifest["run_id"], manifest["files"]
    outcome = load_artifact(directory / "outcome.json")
    if not isinstance(outcome, dict) or outcome.get("run_id") != run_id:
        raise ValueError("Outcome does not belong to this evidence archive")
    if outcome.get("execution") not in ("completed", "failed", "timed_out", "interrupted"):
        raise ValueError("Invalid reproduction execution status")
    if outcome.get("qualification") not in ("qualified", "rejected", "pending"):
        raise ValueError("Invalid reproduction qualification")
    if outcome["qualification"] == "qualified" and (
        outcome["execution"] != "completed" or not set(NUMERIC_EVIDENCE) <= files.keys()
    ):
        raise ValueError("Qualified reproduction is missing its experiment or evaluation evidence")
    if outcome.get("review") is not None:
        review = outcome["review"]
        if (not isinstance(review, dict) or "review.json" not in files
                or load_artifact(directory / "review.json") != review):
            raise ValueError("Review receipt and reproduction outcome disagree")
        if review.get("status") in ("approve", "reject"):
            if not {*NUMERIC_EVIDENCE, "review-packet.json"} <= files.keys():
                raise ValueError("Accepted review receipt is missing its numeric evidence packet")
            packet = make_review_packet(directory)
            if (load_artifact(directory / "review-packet.json") != packet
                    or review.get("evidence_sha256") != packet["evidence_sha256"]):
                raise ValueError("Review receipt is stale for the archived evidence")
            qualified = review["status"] == "approve"
            if outcome["qualification"] != ("qualified" if qualified else "rejected"):
                raise ValueError("Review receipt and qualification disagree")
    if outcome["execution"] == "completed":
        verify_completed_reproduction(directory, files, outcome)
    return {
        "run_id": run_id, "directory": str(directory), "status": "verified",
        "execution": outcome["execution"], "qualification": outcome["qualification"],
        "evidence_sha256": manifest["evidence_sha256"], "file_count": len(files),
    }


def verify_completed_reproduction(directory, files, outcome):
    if not PROCESS_LOGS <= files.keys():
        raise ValueError("Completed reproduction is missing candidate or evaluator process logs")
    if not {"prediction.json", "evaluation.json", "symbolic.json"} <= files.keys():
        raise ValueError("Completed reproduction is missing its numerical evidence")
    prediction = load_artifact(directory / "prediction.json")
    evaluation = load_artifact(directory / "evaluation.json")
    if (load_artifact(directory / "candidate/stdout.log") != prediction
            or load_artifact(directory / "evaluator/stdout.log") != evaluation):
        raise ValueError("Saved experiment or evaluator evidence differs from process stdout")
    study = load_artifact(directory / "study.json")
    protocol = fhs_study()
    if (not isinstance(study, dict) or outcome.get("study") != "fhs-2005"
            or any(study.get(key) != value for key, value in protocol.items())):
        raise ValueError("The recorded study differs from the frozen FHS protocol")
    backend = study.get("review_backend")
    review = outcome.get("review")
    if backend is not None and (not isinstance(backend, str) or backend not in ADAPTERS):
        raise ValueError("The recorded Agent review backend is invalid")
    if review is not None and (review.get("mode") != "agent" or review.get("backend") != backend):
        raise ValueError("The review receipt does not match the requested Agent backend")
    if backend and outcome["qualification"] == "qualified" and (
        not review or review.get("status") != "approve" or review.get("agent_status") != "succeeded"
    ):
        raise ValueError("Requested Agent review is missing a successful approval")

    from .fhs_evaluator import evaluate

    reference = evaluate({"cases": study["cases"], "predictions": prediction})
    if not isinstance(evaluation, dict) or evaluation.get("status") != reference["status"]:
        raise ValueError("Independent evaluator verdict disagrees with the archived evaluation")
    if outcome["qualification"] == "qualified":
        controls = load_artifact(directory / "controls.json")
        symbolic = load_artifact(directory / "symbolic.json")
        if (reference["status"] != "qualified" or not isinstance(symbolic, dict) or symbolic.get("status") != "pass"
                or not isinstance(evaluation.get("checks"), list) or not evaluation["checks"]
                or not all(isinstance(check, dict) and check.get("passed") is True for check in evaluation["checks"])
                or controls != control_evidence(prediction) or not all(controls["checks"].values())):
            raise ValueError("Qualified outcome disagrees with its evaluator, controls, or symbolic evidence")


def control_evidence(prediction):
    cases = {case["id"]: case for case in prediction["cases"]}
    coarse, fine = cases["paper_coarse"], cases["paper_fine"]
    gauge = cases["pointwise_gauge"]
    error = max(
        abs(math.remainder(left - right, math.tau))
        for left_plane, right_plane in zip(coarse["phases_rad"], gauge["phases_rad"], strict=True)
        for left_row, right_row in zip(left_plane, right_plane, strict=True)
        for left, right in zip(left_row, right_row, strict=True)
    )
    observations = [{
        "id": case["id"], "mesh": case["mesh"],
        "chern": [round(value) for value in case["raw_chern"]],
        "max_middle_plaquette_phase_rad": max(abs(row[1]) for plane in case["phases_rad"] for row in plane),
        "min_direct_gap_t": case["min_direct_gap_t"],
    } for case in prediction["cases"]]
    largest = {item["id"]: item["max_middle_plaquette_phase_rad"] for item in observations}
    checks = {
        "both_paper_middle_chern_minus_two": all(abs(case["raw_chern"][1] + 2) < 1e-10
                                                for case in (coarse, fine)),
        "fine_middle_field_amplitude_decreases": largest["paper_fine"] < largest["paper_coarse"],
        "pointwise_gauge_preserves_plaquettes": error < 1e-10,
        "reversed_boundary_flips_middle_chern": abs(cases["reversed_boundary"]["raw_chern"][1] - 2) < 1e-10,
        "atomic_control_has_zero_chern": all(abs(value) < 1e-10 for value in cases["atomic_control"]["raw_chern"]),
    }
    return {"checks": checks, "gauge_max_phase_difference_rad": error, "observations": observations}


def make_review_packet(directory):
    evidence = {name: load_artifact(directory / name) for name in NUMERIC_EVIDENCE}
    evidence["source_digests"] = {name: file_digest(directory / name) for name in SOURCE_FILES}
    return {"evidence_sha256": json_digest(evidence), "evidence": evidence}


def review_with_agent(directory, state_dir, run_id, backend, timeout_seconds):
    packet = make_review_packet(directory)
    digest = packet["evidence_sha256"]
    write_json(directory / "review-packet.json", packet)
    seed = state_dir / "reproduction-review" / run_id
    seed.mkdir(parents=True)
    git(seed, "init", "-q", "--template=")
    git_commit_file(seed, "review-packet.json", (directory / "review-packet.json").read_bytes(),
                    "Freeze paper reproduction audit packet", parent=None)
    result = Runtime(state_dir).run(Task(
        "Review review-packet.json against its source conventions and observed controls. "
        "Verify the selected conclusion follows from both paper meshes and the independent "
        "evaluator. Return one JSON object with evidence_sha256 copied from the packet, "
        "decision as approve or reject, and findings as an array of strings.",
        backend, seed, "read-only", timeout_seconds,
    ))
    review = {"mode": "agent", "backend": backend, "agent_run_id": result.run_id,
              "agent_status": result.status, "evidence_sha256": digest, "status": "pending"}
    if result.status != "succeeded":
        return {**review, "error": result.error}
    try:
        answer = load_json(result.response or "", unique_keys=True)
        if (not isinstance(answer, dict) or answer.get("evidence_sha256") != digest
                or answer.get("decision") not in ("approve", "reject")
                or not isinstance(answer.get("findings"), list)
                or not all(isinstance(item, str) for item in answer["findings"])):
            raise ValueError("Agent audit verdict did not match the evidence digest or review contract")
    except ValueError as error:
        return {**review, "error": str(error)}
    return {**review, "status": answer["decision"], "findings": answer["findings"]}


def render_report(study, outcome, controls=None):
    status = {"qualified": "通过", "rejected": "未通过", "pending": "待确认"}[outcome["qualification"]]
    sources = " ".join(f"[{item['title']}]({item['url']})" for item in study["literature"])
    text = [
        f"# {study['title']}", "",
        study["question"], "",
        f"**数值评价 {status}**", "",
        sources, "",
        f"研究假设为{study['hypothesis']}", "",
        f"证伪条件为{study['falsifier']}", "",
    ]
    if controls:
        text += ["| 实验 | 网格 | 三带陈数 | 中间带最大相位绝对值 (rad) | 最小采样能隙 (t) |",
                 "| --- | --- | --- | --- | --- |"]
        for row in controls["observations"]:
            grid = "×".join(map(str, row["mesh"]))
            numbers = ", ".join(map(str, row["chern"]))
            text.append(f"| {row['id']} | {grid} | {numbers} | "
                        f"{row['max_middle_plaquette_phase_rad']:.8g} | {row['min_direct_gap_t']:.8g} |")
        text += ["", "独立评价用四个谱投影算符的乘积重算元胞相位。"
                 "研究范围为论文图 1(a–b) 的两张离散网格。",
                 "[原始元胞相位](prediction.json) · [独立评价](evaluation.json) · [实验与对照](controls.json)",
                 "", f"逐点规范相位扰动的最大场强变化为 {controls['gauge_max_phase_difference_rad']:.3g} rad。",
                 ""]
    if outcome.get("error"):
        text += [f"运行记录为 {outcome['execution']}。{outcome['error']}", ""]
    if outcome.get("review"):
        text += [f"附加 Agent 复核状态为 {outcome['review']['status']}。[复核回执](review.json)", ""]
    text += ["[冻结的研究任务](study.json) · [执行状态](outcome.json) · [证据校验清单](manifest.json)", ""]
    return "\n".join(text)


def reproduce(study_name, state_dir: Path, *, timeout_seconds=90, review_backend=None,
              materials_dataset=None, scheduler_payload=None):
    if study_name != "fhs-2005":
        raise ValueError("Unknown registered reproduction")
    if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= MAX_TIMEOUT_SECONDS:
        raise ValueError("The per-step timeout must be positive and no longer than 24 hours")

    from .science_plugins import materials_evidence, slurm_observations, symbolic_fhs_checks

    state_dir = state_dir.resolve()
    run_id = uuid4().hex
    directory = state_dir / "reproductions" / run_id
    directory.mkdir(parents=True)
    study = fhs_study()
    study["step_timeout_seconds"] = timeout_seconds
    study["review_backend"] = review_backend
    write_json(directory / "study.json", study)
    for artifact, module in SOURCE_FILES.items():
        (directory / artifact).write_bytes(Path(__file__).with_name(module).read_bytes())
    outcome = {
        "schema_version": 1, "run_id": run_id, "study": study_name,
        "started_at": now(), "execution": "running", "qualification": "pending",
        "error": None, "review": None, "steps": {},
    }
    write_json(directory / "outcome.json", outcome)

    cancel = Event()
    controls = None
    try:
        symbolic = symbolic_fhs_checks()
        write_json(directory / "symbolic.json", symbolic)
        if materials_dataset is not None:
            write_json(directory / "materials.json", materials_evidence(materials_dataset))
        if scheduler_payload is not None:
            write_json(directory / "scheduler.json", slurm_observations(scheduler_payload))
        prediction, candidate_time = run_program(
            (directory / "candidate.py").read_bytes(), "candidate.py", {"cases": study["cases"]},
            directory / "candidate", lambda: timeout_seconds, cancel, unique_keys=True,
        )
        outcome["steps"]["candidate_elapsed_seconds"] = candidate_time
        write_json(directory / "prediction.json", prediction)
        evaluation, evaluator_time = run_program(
            (directory / "evaluator.py").read_bytes(), "evaluator.py",
            {"cases": study["cases"], "predictions": prediction},
            directory / "evaluator", lambda: timeout_seconds, cancel, unique_keys=True,
        )
        outcome["steps"]["evaluator_elapsed_seconds"] = evaluator_time
        if not isinstance(evaluation, dict) or evaluation.get("status") not in ("qualified", "rejected"):
            raise ExperimentError("The independent evaluator returned an invalid verdict")
        write_json(directory / "evaluation.json", evaluation)
        outcome["execution"] = "completed"
        outcome["qualification"] = "rejected"
        if evaluation["status"] == "qualified":
            controls = control_evidence(prediction)
            write_json(directory / "controls.json", controls)
            if symbolic.get("status") == "pass" and all(controls["checks"].values()):
                outcome["qualification"] = "qualified"
    except KeyboardInterrupt:
        cancel.set()
        outcome.update(execution="interrupted", qualification="pending", error="Interrupted by the operator")
    except (OSError, ValueError, ImportError) as error:
        timed_out = isinstance(error, TimeoutError) or isinstance(error.__cause__, subprocess.TimeoutExpired)
        outcome.update(execution="timed_out" if timed_out else "failed",
                       qualification="pending", error=str(error))

    if review_backend and outcome["qualification"] == "qualified":
        try:
            review = review_with_agent(directory, state_dir, run_id, review_backend, timeout_seconds)
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            review = {"mode": "agent", "backend": review_backend, "status": "pending", "error": str(error)}
        except KeyboardInterrupt:
            review = {"mode": "agent", "backend": review_backend, "status": "pending",
                      "error": "Interrupted by the operator"}
        outcome["review"] = review
        outcome["qualification"] = {
            "approve": "qualified", "reject": "rejected", "pending": "pending",
        }[review["status"]]
        write_json(directory / "review.json", review)

    outcome["finished_at"] = now()
    write_json(directory / "outcome.json", outcome)
    (directory / "report.md").write_text(render_report(study, outcome, controls), encoding="utf-8", newline="\n")
    digest = seal_archive(directory, run_id)
    return {**outcome, "directory": str(directory), "evidence_sha256": digest}
