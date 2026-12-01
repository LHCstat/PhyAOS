"""Export a frozen symbolic model and grouped cases to the AutoResearch protocol."""

import json
import math
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .autoresearch import EXPERIMENT, numeric_score
from .runtime import git, git_commit_file, write_json


SCORER = """\
import json
import math
import sys


request = json.load(sys.stdin)
targets = request["cases"]["targets"]
predictions = request["predictions"]
if not isinstance(predictions, list) or len(predictions) != len(targets) or not targets:
    raise ValueError("Provide one prediction for each input row")
if any(type(value) not in (int, float) or not math.isfinite(value) for value in predictions):
    raise ValueError("Predictions must be finite numbers")
residuals = [prediction - actual for prediction, actual in zip(predictions, targets, strict=True)]
maximum = max(map(abs, residuals))
rmse = maximum * math.sqrt(math.fsum((error / maximum) ** 2 for error in residuals) / len(residuals)) if maximum else 0.0
print(json.dumps({"score": rmse, "metrics": {"max_abs_error_ev": maximum}}, allow_nan=False))
"""


def render_expression(expression, feature_names):
    if not isinstance(expression, list) or not expression:
        raise ValueError("Invalid symbolic expression")
    operator, *arguments = expression
    if (operator == "feature" and len(arguments) == 1 and isinstance(arguments[0], str)
            and arguments[0] in feature_names):
        return f"float(row[{arguments[0]!r}])"
    if operator == "number" and len(arguments) == 1 and numeric_score(arguments[0]):
        return repr(float(arguments[0]))
    if operator in ("+", "*") and len(arguments) >= 2:
        return "(" + f" {operator} ".join(
            render_expression(argument, feature_names) for argument in arguments
        ) + ")"
    if (operator == "pow" and len(arguments) == 2
            and type(arguments[1]) is int and -8 <= arguments[1] <= 8):
        base = render_expression(arguments[0], feature_names)
        return f"(({base}) ** {arguments[1]})"
    raise ValueError(f"Unsupported symbolic expression operator {operator!r}")


def experiment_source(model, units):
    expression = render_expression(model["expression"], units)
    return (
        "import json\nimport sys\n\n\n"
        "def predict(row):\n"
        f"    return {expression}\n\n\n"
        "rows = json.load(sys.stdin)\n"
        "print(json.dumps([predict(row) for row in rows], allow_nan=False))\n"
    ).encode("ascii")


def problem_text(units):
    features = "\n".join(f"- `{name}` in {unit}" for name, unit in units.items())
    return (
        "# Fit a vacancy energy law\n\n"
        "Predict the energy in eV for each row. The input is a JSON array of objects with the "
        "following geometry and electronic descriptors. Output a JSON array of finite numbers "
        "in the same order. The evaluator scores predictions by RMSE in eV.\n\n"
        f"{features}\n\n"
        "Treat each numeric descriptor as its ratio to one of its declared physical units. "
        "Keep the resulting law invariant under changes of cell representation and equivalent "
        "site ordering. The input contains only descriptors, with energy targets held by the "
        "independent evaluator.\n"
    )


def export_autoresearch(destination: Path, report, cases):
    destination = destination.absolute()
    if destination.exists():
        raise ValueError(f"AutoResearch export path already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    units = report["feature_units"]
    source = experiment_source(report["selected"], units)
    with TemporaryDirectory(dir=destination.parent) as temporary:
        staging = Path(temporary)
        seed = staging / "seed"
        seed.mkdir()
        git(seed, "init", "-q", "--template=")
        git(seed, "config", "core.autocrlf", "false")
        commit = git_commit_file(seed, EXPERIMENT, source, "Freeze discovered energy law", parent=None)
        (staging / "problem.md").write_text(problem_text(units), encoding="utf-8", newline="\n")
        (staging / "evaluate.py").write_text(SCORER, encoding="utf-8", newline="\n")
        for split in ("train", "holdout"):
            write_json(staging / f"{split}.json", cases[split])
        shutil.copytree(staging, destination)
    return {"directory": str(destination), "seed_commit": commit, "case_inputs_only": True}
