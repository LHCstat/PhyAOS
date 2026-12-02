from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from phyaos.paper_intake import freeze_paper_manifest, verify_paper_manifest


class PaperIntakeTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.paper = self.root / "paper.pdf"
        self.paper.write_bytes(b"Synthetic manuscript evidence")
        code = self.root / "code"
        code.mkdir()
        (code / "run.py").write_bytes(b"raise RuntimeError('Never execute intake inputs')\n")
        (code / "empty").mkdir()
        self.sources = [
            {"id": "primary", "role": "manuscript", "path": "paper.pdf", "doi": "10.1234/Case.Test"},
            {"id": "revision", "role": "manuscript", "arxiv": "https://arxiv.org/abs/2401.00001v2"},
            {"id": "code", "role": "code", "path": "code", "url": "https://example.org/project"},
            {"id": "data", "role": "data", "url": "https://example.org/dataset"},
        ]
        self.manifest = {"schema_version": 1, "sources": self.sources}

    def test_cli_freezes_and_verifies_using_the_separate_pin(self):
        manifest = self.root / "sources.json"
        manifest.write_text(json.dumps(self.manifest), encoding="utf-8")
        args = [sys.executable, "-m", "phyaos", "paper"]
        freeze = subprocess.check_output([*args, "freeze", str(manifest), "--root", str(self.root)], timeout=30)
        snapshot = json.loads(freeze)
        frozen_file = self.root / "frozen.json"
        frozen_file.write_bytes(freeze)
        verify = [*args, "verify", str(frozen_file), "--root", str(self.root), "--sha256"]
        verified = subprocess.check_output([*verify, snapshot["manifest_sha256"]], timeout=30)
        self.assertEqual(json.loads(verified), snapshot)
        stale = subprocess.run([*verify, "f" * 64], check=False, capture_output=True, timeout=30)
        self.assertEqual(stale.returncode, 2)
        self.assertIn(b"pinned SHA-256", stale.stderr)

    def test_references_and_local_bytes_are_distinct_and_order_independent(self):
        snapshot = freeze_paper_manifest(self.manifest, self.root)
        reversed_manifest = {**self.manifest, "sources": list(reversed(self.sources))}
        self.assertEqual(freeze_paper_manifest(reversed_manifest, self.root), snapshot)
        self.assertEqual(verify_paper_manifest(snapshot, self.root), snapshot)
        sources = {source["id"]: source for source in snapshot["sources"]}
        self.assertEqual(sources["primary"]["doi"], "10.1234/case.test")
        self.assertEqual(sources["primary"]["evidence"]["sha256"], sha256(self.paper.read_bytes()).hexdigest())
        self.assertEqual(sources["primary"]["evidence"]["kind"], "file")
        self.assertEqual(sources["revision"]["arxiv"], "2401.00001v2")
        self.assertEqual(sources["revision"]["evidence"], {"kind": "reference_only"})
        self.assertEqual(sources["data"]["evidence"], {"kind": "reference_only"})
        self.assertEqual(sources["code"]["evidence"]["kind"], "directory")
        self.assertEqual([entry["path"] for entry in sources["code"]["evidence"]["entries"]], ["empty", "run.py"])

    def test_detects_content_and_tree_edits(self):
        snapshot = freeze_paper_manifest(self.manifest, self.root)
        old_bytes = self.paper.read_bytes()
        self.paper.write_bytes(b"Changed manuscript")
        with self.assertRaisesRegex(ValueError, "primary"):
            verify_paper_manifest(snapshot, self.root)
        self.paper.write_bytes(old_bytes)
        (self.root / "code/empty").rmdir()
        with self.assertRaisesRegex(ValueError, "code"):
            verify_paper_manifest(snapshot, self.root)

    def test_expected_hash_and_frozen_manifest_hash_are_enforced(self):
        self.sources[0]["sha256"] = "f" * 64
        with self.assertRaisesRegex(ValueError, "primary"):
            freeze_paper_manifest(self.manifest, self.root)
        self.sources[0]["sha256"] = sha256(self.paper.read_bytes()).hexdigest()
        snapshot = freeze_paper_manifest(self.manifest, self.root)
        self.assertEqual(verify_paper_manifest(snapshot, self.root), snapshot)
        corrupted = deepcopy(snapshot)
        corrupted["sources"][0]["path"] = "../paper.pdf"
        with self.assertRaisesRegex(ValueError, "manifest SHA-256"):
            verify_paper_manifest(corrupted, self.root)

    def test_rejects_escape_empty_fields_and_inappropriate_locators(self):
        for invalid in ("../paper.pdf", "code/../paper.pdf", "C:/paper.pdf", "code\\run.py", "/paper.pdf", "./paper.pdf"):
            with self.subTest(path=invalid), self.assertRaisesRegex(ValueError, "path"):
                freeze_paper_manifest({**self.manifest, "sources": [{**self.sources[0], "path": invalid}]}, self.root)
        for source in (
            {"id": "paper", "role": "manuscript"},
            {"id": "paper", "role": "manuscript", "doi": "not-a-doi"},
            {"id": "paper", "role": "manuscript", "arxiv": "2413.00001"},
            {"id": "paper", "role": "manuscript", "url": "https://secret@example.org/paper"},
            {"id": "paper", "role": "manuscript", "url": "http://example.org/paper"},
            {"id": "paper", "role": "manuscript", "url": "https://example.org/paper", "sha256": "f" * 64},
            {"id": "paper", "role": "code", "path": "code"},
        ):
            with self.subTest(source=source), self.assertRaises(ValueError):
                freeze_paper_manifest({**self.manifest, "sources": [source]}, self.root)

    def test_rejects_redirected_path_before_opening_a_file(self):
        original = Path.resolve

        def redirected(path, *args, **kwargs):
            if path.name == "paper.pdf":
                return self.root.parent / "outside.pdf"
            return original(path, *args, **kwargs)

        with patch.object(Path, "resolve", new=redirected), self.assertRaisesRegex(ValueError, "outside"):
            freeze_paper_manifest(self.manifest, self.root)

    def test_source_id_must_be_unique_and_version_must_be_an_integer(self):
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            freeze_paper_manifest({**self.manifest, "sources": [self.sources[0], self.sources[0]]}, self.root)
        with self.assertRaisesRegex(ValueError, "schema_version"):
            freeze_paper_manifest({**self.manifest, "schema_version": True}, self.root)

    def test_independent_pin_rejects_locally_resealed_manifest(self):
        snapshot = freeze_paper_manifest(self.manifest, self.root)
        pin = snapshot["manifest_sha256"]
        self.assertEqual(verify_paper_manifest(snapshot, self.root, expected_sha256=pin), snapshot)
        self.sources[-1]["url"] = "https://example.org/different-dataset"
        rewritten = freeze_paper_manifest(self.manifest, self.root)
        with self.assertRaisesRegex(ValueError, "pinned SHA-256"):
            verify_paper_manifest(rewritten, self.root, expected_sha256=pin)
