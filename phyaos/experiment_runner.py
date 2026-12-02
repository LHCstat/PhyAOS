"""Run one standalone experiment or scorer and decode its JSON output."""

from base64 import b64encode
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

from .backends import finite_float
from .runtime import OutputLimitExceeded, execute, find_on_path, remaining_time


MAX_OUTPUT_BYTES = 5 * 1024 * 1024
DOCKER_CONTROL_TIMEOUT = 10
CONTAINER_BOOTSTRAP = """\
import base64, json, pathlib, subprocess, sys, tempfile
source, request, filename = json.load(sys.stdin)
path = pathlib.Path(filename)
if path.name != filename:
    raise ValueError("Expected a standalone script filename")
path.write_bytes(base64.b64decode(source, validate=True))
with tempfile.TemporaryFile("w+b", dir=".") as incoming:
    incoming.write(request.encode("utf-8"))
    incoming.seek(0)
    raise SystemExit(subprocess.call([sys.executable, "-I", "-B", filename], stdin=incoming))
"""


class ExperimentError(ValueError):
    """The candidate or evaluator could not produce a usable result."""


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key {key!r}")
        result[key] = value
    return result


def _preserve_decimal_float(token):
    number = finite_float(token)
    try:
        if Decimal(str(number)) == Decimal(token):
            return number
    except InvalidOperation:
        pass
    raise ValueError("JSON parsing cannot preserve a number's decimal value")


def load_json(source: str, *, unique_keys: bool = False, preserve_decimal: bool = False):
    return json.loads(source, parse_float=_preserve_decimal_float if preserve_decimal else finite_float,
                      parse_constant=finite_float,
                      object_pairs_hook=unique_object if unique_keys else None)


def docker_control(command: list[str], timeout: float):
    return subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
    )


@dataclass(frozen=True)
class DockerRunner:
    executable: str
    image_id: str

    @classmethod
    def resolve(cls, reference: str, remaining: Callable[[], float]):
        executable = find_on_path("docker")
        if not executable or (os.name == "nt" and Path(executable).suffix.lower() != ".exe"):
            raise OSError("A native Docker CLI on PATH is required for container execution")
        result = docker_control(
            [executable, "image", "inspect", "--", reference],
            min(DOCKER_CONTROL_TIMEOUT, remaining()),
        )
        if result.returncode:
            raise OSError(f"Could not inspect local Docker image {reference!r}: {result.stderr.strip()}")
        try:
            inspected = json.loads(result.stdout)
            image, = inspected
        except (ValueError, TypeError) as error:
            raise OSError("Docker image inspection must return exactly one image") from error
        if not isinstance(image, dict):
            raise OSError("Docker returned invalid image metadata")
        config = image.get("Config")
        image_id = image.get("Id")
        if (image.get("Os") != "linux" or not isinstance(config, dict)
                or config.get("Volumes") not in (None, {})
                or not isinstance(image_id, str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id)):
            raise OSError("The Docker image must be a Linux image without declared volumes")
        return cls(executable, image_id)

    def run(self, source: bytes, filename: str, request: str, logs: Path,
            remaining: Callable[[], float], cancel: Event) -> int:
        name = f"phyaos-{uuid4().hex}"
        create = [
            self.executable, "container", "create", f"--name={name}", "--interactive",
            "--pull=never", "--network=none", "--ipc=none", "--read-only", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--user=65534:65534", "--pids-limit=32",
            "--memory=256m", "--cpus=1", "--log-driver=none",
            "--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=16m,mode=1777",
            "--env=HOME=/tmp", "--workdir=/tmp", "--entrypoint=python",
            self.image_id, "-I", "-B", "-c", CONTAINER_BOOTSTRAP,
        ]
        envelope = json.dumps([b64encode(source).decode("ascii"), request, filename])
        create_timeout = min(DOCKER_CONTROL_TIMEOUT, remaining())
        uncertain_create = False
        failure = None
        try:
            try:
                result = docker_control(create, create_timeout)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                uncertain_create = True
                raise
            if result.returncode:
                raise OSError(f"Docker could not create the experiment container: {result.stderr.strip()}")
            return execute(
                [self.executable, "container", "start", "--attach", "--interactive", name],
                envelope, logs, logs, remaining(), cancel=cancel, output_limit=MAX_OUTPUT_BYTES,
            )
        except (Exception, KeyboardInterrupt) as error:
            failure = error
            raise
        finally:
            # Killing an attached client does not necessarily stop its daemon-side container.
            try:
                self.remove(name, uncertain_create)
            except OSError as cleanup_error:
                with suppress(OSError):
                    (logs / "docker-cleanup.log").write_text(str(cleanup_error) + "\n", encoding="utf-8")
                if isinstance(failure, KeyboardInterrupt):
                    failure.add_note(str(cleanup_error))
                elif failure is not None:
                    raise OSError(f"{failure}. {cleanup_error}") from failure
                else:
                    raise

    def remove(self, name: str, uncertain_create: bool) -> None:
        deadline = monotonic() + DOCKER_CONTROL_TIMEOUT
        command = [self.executable, "container", "rm", "--force", "--volumes", name]
        while True:
            try:
                result = docker_control(command, remaining_time(DOCKER_CONTROL_TIMEOUT, deadline))
            except (OSError, subprocess.TimeoutExpired) as error:
                raise OSError(f"Docker container cleanup could not be verified for {name}") from error
            if not result.returncode:
                return
            if "No such container" not in result.stderr:
                raise OSError(f"Docker could not remove {name}: {result.stderr.strip()}")
            if not uncertain_create:
                return
            sleep(min(0.25, max(0, deadline - monotonic())))


def run_program(source: bytes, filename: str, request, logs: Path, remaining: Callable[[], float],
                cancel: Event, runner: DockerRunner | None = None, *, unique_keys: bool = False):
    logs.mkdir(parents=True)
    data = json.dumps(request, allow_nan=False)
    start = monotonic()
    try:
        if runner is not None:
            status = runner.run(source, filename, data, logs, remaining, cancel)
        else:
            with TemporaryDirectory(dir=logs) as directory:
                cwd = Path(directory)
                (cwd / filename).write_bytes(source)
                status = execute([sys.executable, "-I", filename], data, cwd, logs, remaining(),
                                 cancel=cancel, output_limit=MAX_OUTPUT_BYTES)
    except subprocess.TimeoutExpired as error:
        raise ExperimentError(f"{filename} exceeded its time limit") from error
    except OutputLimitExceeded as error:
        raise ExperimentError(f"{filename} exceeded its output limit of 5 MiB per stream") from error
    elapsed = monotonic() - start
    if status:
        raise ExperimentError(f"{filename} exited with code {status}")
    output = logs / "stdout.log"
    if output.stat().st_size > MAX_OUTPUT_BYTES:
        raise ExperimentError(f"{filename} emitted more than 5 MiB")
    try:
        return load_json(output.read_text(encoding="utf-8-sig"), unique_keys=unique_keys), elapsed
    except (UnicodeError, RecursionError, json.JSONDecodeError) as error:
        raise ExperimentError(f"{filename} must emit one JSON value") from error
    except ValueError as error:
        raise ExperimentError(f"{filename} returned invalid JSON: {error}") from error
