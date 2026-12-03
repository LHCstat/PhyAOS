from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase


class PaperPipelineTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def write_json(self, name, data):
        path = self.root / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def cli(self, *args, expected=0):
        result = subprocess.run([sys.executable, "-m", "phyaos", "paper", *map(str, args)],
                                capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(result.returncode, expected, result.stderr)
        return json.loads(result.stdout) if expected == 0 else result.stderr

    def test_frozen_sources_bind_claims_and_quantitative_assessment(self):
        (self.root / "study.txt").write_text("Synthetic reference study\n", encoding="utf-8")
        manifest = self.write_json("sources.json", {"schema_version": 1, "sources": [
            {"id": "primary", "role": "manuscript", "path": "study.txt"},
        ]})
        sources = self.cli("freeze", manifest, "--root", self.root)
        frozen_sources = self.write_json("frozen-sources.json", sources)
        paper_pin = sources["manifest_sha256"]
        extracted = self.cli("extract", frozen_sources, "--root", self.root, "--sha256", paper_pin)
        self.assertEqual(extracted["sources"][0]["documents"][0]["pages"][0]["text"], "Synthetic reference study\n")
        annotations = self.write_json("annotations.json", {"schema_version": 1, "selected_target_ids": ["energy"],
            "claims": [{"id": "energy", "kind": "result", "summary": "Proposed energy benchmark.",
                        "spans": [{"source_id": "primary", "document_path": "study.txt", "ordinal": 1,
                                   "start": 0, "end": 9, "excerpt": "Synthetic"}]}]})
        claims = self.cli("freeze-claims", frozen_sources, annotations, "--root", self.root, "--sha256", paper_pin)
        self.assertEqual(claims["manifest_sha256"], paper_pin)
        self.assertEqual(claims["selected_target_ids"], ["energy"])
        self.assertEqual(claims["claims"][0]["status"], "proposed")
        self.assertEqual(claims["claims"][0]["spans"][0]["excerpt"], "Synthetic")
        rubric = self.write_json("rubric.json", {"schema_version": 1, "paper_manifest_sha256": paper_pin,
            "metrics": [{"id": "energy", "required": True, "unit": "eV", "target": 0,
                         "absolute_tolerance": 0}]})
        frozen_rubric = self.cli("freeze-rubric", rubric)
        rubric_pin = frozen_rubric["rubric_sha256"]
        rubric_path = self.write_json("frozen-rubric.json", frozen_rubric)
        attempt = self.write_json("attempt.json", {"schema_version": 1, "attempt_id": "candidate",
            "paper_manifest_sha256": paper_pin, "rubric_sha256": rubric_pin,
            "measurements": [{"metric_id": "energy", "status": "measured", "value": 0.5,
                              "unit": "eV", "evidence_sha256": "a" * 64}]})
        failed = self.cli("assess", rubric_path, attempt, "--sha256", rubric_pin)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["paper_manifest_sha256"], paper_pin)
        original = attempt.read_text(encoding="utf-8")
        attempt.write_text(original.replace('"value": 0.5', '"value": 1e-400'), encoding="utf-8")
        error = self.cli("assess", rubric_path, attempt, "--sha256", rubric_pin, expected=2)
        self.assertIn("cannot preserve", error)
        attempt.write_text(original.replace('"value": 0.5', '"value": 0.0'), encoding="utf-8")
        self.assertEqual(self.cli("assess", rubric_path, attempt, "--sha256", rubric_pin)["status"], "fully")
        error = self.cli("assess", rubric_path, attempt, "--sha256", "b" * 64, expected=2)
        self.assertIn("pinned SHA-256", error)

        evidence_root = self.root / "local-evidence"
        evidence_root.mkdir()
        evidence = b'{"measured_energy_ev": 0.0}\n'
        digest = sha256(evidence).hexdigest()
        artifact = evidence_root / digest
        artifact.write_bytes(evidence)
        verified_attempt = json.loads(attempt.read_text(encoding="utf-8"))
        verified_attempt["measurements"][0]["evidence_sha256"] = digest
        attempt.write_text(json.dumps(verified_attempt), encoding="utf-8")
        command = ("assess", rubric_path, attempt, "--sha256", rubric_pin, "--evidence-root", evidence_root)
        verified = self.cli(*command)
        self.assertEqual(verified["status"], "fully")
        self.assertEqual(verified["evidence_verification"], {"mode": "local_sha256", "files": 1})
        artifact.write_bytes(evidence.replace(b"0.0", b"1.0"))
        error = self.cli(*command, expected=2)
        self.assertIn("SHA-256", error)
