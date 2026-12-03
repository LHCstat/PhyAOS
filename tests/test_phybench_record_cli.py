from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from phyaos.phybench import freeze_manifest, plan_runs
from test_phybench import fixture_manifest, fixture_result


class PhyBenchRecordCLITests(TestCase):
    def test_records_exact_observation_bytes_and_compares_the_row(self):
        frozen = freeze_manifest(fixture_manifest())
        pin = frozen["manifest_sha256"]
        run = next(item for item in plan_runs(frozen, expected_manifest_sha256=pin)
                   if item["arm"] == "native" and item["seed"] == 4)
        native = fixture_result(frozen, "native", 4, cost=0)
        observed = {"run_sha256": run["run_sha256"], "status": "completed", "metrics": native["metrics"]}
        raw = json.dumps(observed).encode("utf-8-sig") + b"\r\n"

        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            manifest, run_file, observation, rows = (directory / name for name in
                                                     ("frozen.json", "run.json", "observation.json", "rows.json"))
            manifest.write_text(json.dumps(frozen), encoding="utf-8")
            run_file.write_text(json.dumps(run), encoding="utf-8")
            observation.write_bytes(raw)
            cmd = [sys.executable, "-m", "phyaos", "bench"]
            record = json.loads(subprocess.check_output(
                [*cmd, "record", str(manifest), str(run_file), str(observation), "--sha256", pin], timeout=20,
            ))
            self.assertEqual(record["evidence_sha256"], sha256(raw).hexdigest())
            self.assertEqual(record["metrics"]["cost_usd"], 0)
            rows.write_text(json.dumps([record, fixture_result(frozen, "with-memory", 4, correctness=0.5, cost=0)]),
                            encoding="utf-8")
            report = json.loads(subprocess.check_output([*cmd, "compare", str(manifest), str(rows)], timeout=20))
            self.assertEqual(report["comparisons"]["with-memory"]["paired_deltas"]["correctness"]["mean"], -0.5)
            run_file.write_text("[" * 3000 + "0" + "]" * 3000, encoding="utf-8")
            rejected = subprocess.run([*cmd, "record", str(manifest), str(run_file), str(observation), "--sha256", pin],
                                      capture_output=True, encoding="utf-8", timeout=20)
            self.assertEqual(rejected.returncode, 2)
            self.assertEqual(rejected.stdout, "")
            self.assertNotIn("Traceback", rejected.stderr)
