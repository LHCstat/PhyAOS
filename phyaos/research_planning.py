"""Validate a provider-neutral research planning handoff offline."""

from hashlib import sha256
from math import isfinite
import re

from .experiment_runner import load_json
from .research_plan import MAX_PLAN_BYTES, load_plan_json, validate_execution_plan, validate_plan_controls
from .research_workflow import ACTION_APPROVAL_ERRORS, ACTIONS, canonical, digest, validate_workflow_actions


_SHA256 = re.compile(r"[a-f0-9]{64}")
_REQUEST_FIELDS = {"schema_version", "goal", "project", "max_seconds", "parallelism", "actions", "request_sha256"}
_PROPOSAL_FIELDS = {"schema_version", "request_sha256", "steps"}
_ADOPTION_FIELDS = {"schema_version", "request_sha256", "proposal_sha256", "plan_sha256", "plan"}
_EVALUATION_FIELDS = {"schema_version", "plan_sha256", "status", "feedback"}
MAX_EVALUATION_BYTES = 65536
_MAX_FEEDBACK_BYTES = 4096


def _canonical_document(value, label):
    try:
        text = canonical(value)
        if len(text) > MAX_PLAN_BYTES:
            raise ValueError(f"{label} exceeds the {MAX_PLAN_BYTES}-byte size limit")
        valid_json = load_json(text, unique_keys=True) == value
    except (RecursionError, TypeError) as error:
        raise ValueError(f"{label} must contain finite JSON data") from error
    if not valid_json:
        raise ValueError(f"{label} must contain finite JSON data")
    return text


def prepare_planning_request(goal, project, *, allowed_actions, max_seconds, parallelism) -> dict:
    """Freeze a goal, explicit action metadata and execution limits for a planner."""
    if not isinstance(goal, str) or not goal.strip() or "\0" in goal:
        raise ValueError("Planning goal must be nonempty text without NUL characters")
    try:
        goal.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("Planning goal must contain valid Unicode") from error
    if not isinstance(allowed_actions, (list, tuple)) or not 1 <= len(allowed_actions) <= len(ACTIONS):
        raise ValueError("Planning requires a nonempty list of allowed registered actions")
    if any(not isinstance(name, str) or name not in ACTIONS for name in allowed_actions):
        raise ValueError("Planning allowlist contains an unregistered action")
    if len(set(allowed_actions)) != len(allowed_actions):
        raise ValueError("Planning allowlist contains a duplicate action")
    actions = [{"name": name, "input_fields": sorted(ACTIONS[name]),
                "approval_required": name in ACTION_APPROVAL_ERRORS} for name in sorted(allowed_actions)]
    request = {
        "schema_version": 1, "goal": goal, "actions": actions,
        **validate_plan_controls(project, max_seconds, parallelism),
    }
    frozen = {**request, "request_sha256": digest(request)}
    _canonical_document(frozen, "Planning request")
    return frozen


def _verify_request(request, pin):
    if not isinstance(pin, str) or not _SHA256.fullmatch(pin):
        raise ValueError("Expected planning request pin must be a SHA-256 digest")
    if not isinstance(request, dict) or request.keys() != _REQUEST_FIELDS:
        raise ValueError("Invalid planning request fields")
    actions = request["actions"]
    if not isinstance(actions, list) or any(not isinstance(row, dict) for row in actions):
        raise ValueError("Invalid planning request actions")
    rebuilt = prepare_planning_request(
        request["goal"], request["project"], allowed_actions=[row.get("name") for row in actions],
        max_seconds=request["max_seconds"], parallelism=request["parallelism"],
    )
    if rebuilt["request_sha256"] != pin:
        raise ValueError("Planning request does not match the expected pin")
    if _canonical_document(request, "Planning request") != canonical(rebuilt):
        raise ValueError("Planning request metadata or digest does not match its frozen content")
    return rebuilt


def _validate_plan_actions(plan):
    validate_workflow_actions(plan["steps"])
    for step in plan["steps"]:
        if step["action"] == "memory-recall":
            project = step["inputs"]["project"]
            if not isinstance(project, dict) and project != plan["project"]:
                raise ValueError("Workflow memory recall is limited to its own project")


def _validate_request_actions(plan, request):
    allowed = {row["name"] for row in request["actions"]}
    for step in plan["steps"]:
        if step["action"] not in allowed:
            raise ValueError(f"Step {step['id']!r} uses an action outside the allowed list")


def adopt_planning_proposal(request, proposal, *, expected_request_sha256) -> dict:
    """Bind and validate a proposal for manual handoff to the scheduler."""
    frozen = _verify_request(request, expected_request_sha256)
    if not isinstance(proposal, dict) or proposal.keys() != _PROPOSAL_FIELDS:
        raise ValueError("Invalid planning proposal fields")
    if type(proposal["schema_version"]) is not int or proposal["schema_version"] != 1:
        raise ValueError("Planning proposal schema_version must be the integer 1")
    if proposal["request_sha256"] != frozen["request_sha256"]:
        raise ValueError("Planning proposal belongs to a different request")
    payload = _canonical_document(proposal, "Planning proposal")
    plan = validate_execution_plan({
        "schema_version": 1, "description": frozen["goal"], "project": frozen["project"],
        "max_seconds": frozen["max_seconds"], "parallelism": frozen["parallelism"], "steps": proposal["steps"],
    })
    _validate_request_actions(plan, frozen)
    _validate_plan_actions(plan)
    adoption = {
        "schema_version": 1, "request_sha256": frozen["request_sha256"],
        "proposal_sha256": sha256(payload.encode("ascii")).hexdigest(),
        "plan_sha256": digest(plan), "plan": plan,
    }
    _canonical_document(adoption, "Planning adoption")
    return adoption


def validate_adopted_plan(adoption, *, expected_plan_sha256) -> dict:
    """Return the canonical scheduler plan after checking its independent pin."""
    if not isinstance(expected_plan_sha256, str) or not _SHA256.fullmatch(expected_plan_sha256):
        raise ValueError("Expected execution plan pin must be a SHA-256 digest")
    if not isinstance(adoption, dict) or adoption.keys() != _ADOPTION_FIELDS:
        raise ValueError("Invalid planning adoption fields")
    if type(adoption["schema_version"]) is not int or adoption["schema_version"] != 1:
        raise ValueError("Planning adoption schema_version must be the integer 1")
    for field in ("request_sha256", "proposal_sha256", "plan_sha256"):
        if not isinstance(adoption[field], str) or not _SHA256.fullmatch(adoption[field]):
            raise ValueError(f"Planning adoption {field} must be a SHA-256 digest")
    if adoption["plan_sha256"] != expected_plan_sha256:
        raise ValueError("Planning adoption does not match the expected execution plan pin")
    _canonical_document(adoption, "Planning adoption")
    plan = validate_execution_plan(adoption["plan"])
    if canonical(adoption["plan"]) != canonical(plan):
        raise ValueError("Planning adoption must contain a canonical execution plan")
    if digest(plan) != expected_plan_sha256:
        raise ValueError("Planning adoption does not match the expected execution plan pin")
    _validate_plan_actions(plan)
    return plan


def _read_pinned_json(payload, pin, *, label, max_bytes, wrapped=False):
    if not isinstance(pin, str) or not _SHA256.fullmatch(pin):
        raise ValueError(f"Expected {label} pin must be a SHA-256 digest")
    if not isinstance(payload, bytes) or not 1 <= len(payload) <= max_bytes:
        raise ValueError(f"Expected between 1 and {max_bytes} bytes from the {label} file")
    if sha256(payload).hexdigest() != pin:
        raise ValueError(f"The {label} file does not match the expected pin")
    try:
        return load_plan_json(payload.decode("utf-8-sig"), wrapped=wrapped)
    except ValueError as error:
        raise ValueError(f"Invalid {label} file: {error}") from error


def _verify_evaluator_feedback(feedback_bytes, pin, plan_pin):
    evaluation = _read_pinned_json(feedback_bytes, pin, label="evaluation", max_bytes=MAX_EVALUATION_BYTES)
    if not isinstance(evaluation, dict) or evaluation.keys() != _EVALUATION_FIELDS:
        raise ValueError("Invalid evaluation fields")
    if type(evaluation["schema_version"]) is not int or evaluation["schema_version"] != 1:
        raise ValueError("The evaluation schema_version must be the integer 1")
    if evaluation["plan_sha256"] != plan_pin:
        raise ValueError("The evaluation belongs to a different execution plan")
    if evaluation["status"] not in ("satisfied", "revise"):
        raise ValueError("The evaluation status must be satisfied or revise")
    feedback = evaluation["feedback"]
    if not isinstance(feedback, str) or not feedback.strip() or "\0" in feedback:
        raise ValueError("The evaluation feedback must be nonempty text without NUL characters")
    if len(feedback.encode("utf-8")) > _MAX_FEEDBACK_BYTES:
        raise ValueError(f"The evaluation feedback exceeds the {_MAX_FEEDBACK_BYTES}-byte size limit")
    return evaluation


def _validate_revision_evidence(
    request, adoption_bytes, feedback_bytes, *,
    expected_request_sha256, expected_adoption_sha256, expected_feedback_sha256,
):
    frozen = _verify_request(request, expected_request_sha256)
    adoption = _read_pinned_json(adoption_bytes, expected_adoption_sha256, label="adoption",
                                 max_bytes=MAX_PLAN_BYTES + 3, wrapped=True)
    if not isinstance(adoption, dict):
        raise ValueError("Invalid planning adoption fields")
    plan = validate_adopted_plan(adoption, expected_plan_sha256=adoption.get("plan_sha256"))
    plan_pin = adoption["plan_sha256"]
    controls = ("project", "max_seconds", "parallelism")
    if (adoption["request_sha256"] != frozen["request_sha256"] or plan["description"] != frozen["goal"]
            or any(plan[field] != frozen[field] for field in controls)):
        raise ValueError("Adopted plan does not match the frozen planning request")
    _validate_request_actions(plan, frozen)
    evaluation = _verify_evaluator_feedback(feedback_bytes, expected_feedback_sha256, plan_pin)
    bindings = {"request_sha256": expected_request_sha256, "plan_sha256": plan_pin,
                "adoption_sha256": expected_adoption_sha256, "evaluation_sha256": expected_feedback_sha256}
    return frozen, evaluation, bindings


def _revision_from_evidence(frozen, evaluation, bindings, *, remaining_seconds, remaining_rounds):
    if (type(remaining_seconds) not in (int, float) or remaining_seconds < 0
            or isinstance(remaining_seconds, float) and not isfinite(remaining_seconds)):
        raise ValueError("Remaining seconds must be a finite non-negative number")
    if type(remaining_rounds) is not int or remaining_rounds < 0:
        raise ValueError("Remaining rounds must be a non-negative integer")

    next_request = None
    if evaluation["status"] == "satisfied":
        status = "satisfied"
    elif remaining_seconds == 0 or remaining_rounds == 0:
        status = "budget_exhausted"
    else:
        goal = f"{frozen['goal']}\n\nIndependent evaluator feedback for plan {bindings['plan_sha256']}\n"
        next_request = prepare_planning_request(
            goal + evaluation["feedback"], frozen["project"],
            allowed_actions=[row["name"] for row in frozen["actions"]],
            max_seconds=min(remaining_seconds, frozen["max_seconds"]), parallelism=frozen["parallelism"],
        )
        status = "next_round"
    return {
        "schema_version": 1, **bindings,
        "remaining_seconds": remaining_seconds,
        "remaining_rounds": remaining_rounds, "status": status, "next_request": next_request,
    }


def revise_planning_request(
    request, adoption_bytes, feedback_bytes, *,
    expected_request_sha256, expected_adoption_sha256, expected_feedback_sha256,
    remaining_seconds, remaining_rounds,
) -> dict:
    """Prepare a next-round request offline from independently pinned feedback."""
    evidence = _validate_revision_evidence(
        request, adoption_bytes, feedback_bytes, expected_request_sha256=expected_request_sha256,
        expected_adoption_sha256=expected_adoption_sha256, expected_feedback_sha256=expected_feedback_sha256,
    )
    return _revision_from_evidence(*evidence, remaining_seconds=remaining_seconds, remaining_rounds=remaining_rounds)
