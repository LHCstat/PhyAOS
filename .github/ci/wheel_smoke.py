"""Install the built wheel in a clean environment and exercise its CLI."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import venv


INSTALLED_VERSION = """\
from importlib.metadata import distribution
from pathlib import Path
import sys

import phyaos
from phyaos._slurm_checker import check
from phyaos._wannier_checker import check as wannier

package = distribution("phyaos")
assert sys.prefix != sys.base_prefix
assert Path(phyaos.__file__).resolve() == Path(package.locate_file("phyaos/__init__.py")).resolve()
assert Path(phyaos.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert callable(check.check)
assert callable(wannier.parse_hr)
print(package.version)
"""


def run(command, cwd: Path) -> str:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    result = subprocess.run(command, cwd=cwd, encoding="utf-8", errors="replace",
                            capture_output=True, env=env, timeout=180)
    if result.returncode:
        raise RuntimeError(f"{command} exited with {result.returncode}\n"
                           f"{result.stdout}{result.stderr}")
    return result.stdout.strip()


def smoke_test(wheel: Path, directory: Path) -> None:
    environment = directory / "venv"
    venv.EnvBuilder(with_pip=True).create(environment)
    scripts = environment / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    phyaos = scripts / ("phyaos.exe" if os.name == "nt" else "phyaos")
    # Activate the extra on the local wheel by using a direct file reference.
    run([python, "-I", "-m", "pip", "install", f"phyaos[all] @ {wheel.as_uri()}"], directory)
    run([python, "-I", "-m", "pip", "check"], directory)
    version = run([python, "-I", "-c", INSTALLED_VERSION], directory)
    if run([phyaos, "--version"], directory) != version:
        raise ValueError("Console entry point version differs from wheel metadata")
    if run([python, "-I", "-m", "phyaos", "--version"], directory) != version:
        raise ValueError("Module entry point version differs from wheel metadata")

    # This fixture is copied scheduler evidence. No Slurm service is involved.
    scheduler = directory / "scheduler.json"
    scheduler.write_text(json.dumps({
        "job_id": "42",
        "observations": [{
            "observed_at": "2026-01-01T00:00:00Z",
            "records": [{"JobID": "42", "State": "COMPLETED", "ExitCode": "0:0"}],
        }],
    }), encoding="utf-8")
    outcome = json.loads(run(
        [phyaos, "reproduce", "fhs-2005", "--slurm-evidence", scheduler], directory
    ))
    if (outcome["execution"], outcome["qualification"]) != ("completed", "qualified"):
        raise ValueError(f"Unexpected reproduction verdict: {outcome}")
    archive = Path(outcome["directory"])
    evidence = json.loads((archive / "scheduler.json").read_text(encoding="utf-8"))
    if evidence["latest"]["status"] != "scheduler_completed":
        raise ValueError(f"Packaged Slurm checker did not read copied evidence: {evidence}")
    run([phyaos, "verify-reproduction", archive], directory)
    print(f"Wheel {wheel.name} installed and verified outside the checkout ({version})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path, help="directory containing the newly built wheel")
    args = parser.parse_args()
    dist = args.dist.resolve()
    wheels = sorted(dist.glob("phyaos-*.whl"))
    sources = sorted(dist.glob("phyaos-*.tar.gz"))
    if len(wheels) != 1 or len(sources) != 1:
        parser.error("expected exactly one phyaos wheel and sdist in the build directory")
    with tarfile.open(sources[0], "r:gz") as source:
        packaged = {member.name.partition("/")[2] for member in source if member.isfile()}
    required = {"README.md", "AGENTS.md", "CHANGELOG.md", "PROJECT_STATE.md", "docs/ARCHITECTURE.md",
                "docs/RELEASE.md", "examples/smoke.md", "schemas/run-v1.schema.json", "skills/materials/README.md"}
    if required - packaged:
        raise ValueError(f"Source distribution omits {sorted(required - packaged)}")
    with TemporaryDirectory(prefix="phyaos-wheel-") as directory:
        smoke_test(wheels[0], Path(directory))
    hashes = []
    for path in (*sources, *wheels):
        with path.open("rb") as artifact:
            hashes.append(f"{file_digest(artifact, 'sha256').hexdigest()}  {path.name}\n")
    (dist / "SHA256SUMS").write_text("".join(hashes), encoding="ascii", newline="\n")


if __name__ == "__main__":
    main()
