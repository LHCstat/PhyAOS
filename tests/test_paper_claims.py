from copy import deepcopy
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from phyaos.autoresearch import json_digest
from phyaos.paper_claims import freeze_paper_claims
from phyaos.paper_intake import freeze_paper_manifest
from test_paper_text import synthetic_pdf


class PaperClaimsTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.text = "Synthetic α🌟\nParameter t = 2.\nResult E = 3.\n"
        self.path = self.root / "article.md"
        self.path.write_bytes(self.text.replace("\n", "\r\n").encode("utf-8-sig"))
        self.snapshot = self.freeze({"id": "article", "role": "manuscript", "path": "article.md"})
        self.pin = self.snapshot["manifest_sha256"]

    def freeze(self, *sources):
        return freeze_paper_manifest({"schema_version": 1, "sources": list(sources)}, self.root)

    def span(self, excerpt, *, text=None, source="article", path="article.md", ordinal=1):
        start = (self.text if text is None else text).index(excerpt)
        return {"source_id": source, "document_path": path, "ordinal": ordinal,
                "start": start, "end": start + len(excerpt), "excerpt": excerpt}

    def annotations(self):
        return {
            "schema_version": 1,
            "claims": [
                {"id": "result", "kind": "result", "summary": "Proposed value for the synthetic target.",
                 "spans": [self.span("Result E = 3.")]},
                {"id": "parameter", "kind": "parameter", "summary": "A proposed interpretation of t.",
                 "spans": [self.span("Parameter t = 2."), self.span("α🌟\nParameter")]},
            ],
            "selected_target_ids": ["result", "parameter"],
        }

    def test_exact_unicode_spans_provenance_and_stable_digest(self):
        annotations = self.annotations()
        report = freeze_paper_claims(self.snapshot, self.root, annotations, expected_manifest_sha256=self.pin)
        self.assertEqual(report["manifest_sha256"], self.pin)
        self.assertEqual(report["selected_target_ids"], ["parameter", "result"])
        parameter, result = report["claims"]
        self.assertEqual((parameter["id"], result["id"]), ("parameter", "result"))
        self.assertEqual([row["status"] for row in report["claims"]], ["proposed", "proposed"])
        first = parameter["spans"][0]
        self.assertEqual(first["excerpt"], "α🌟\nParameter")
        self.assertEqual(first["start"], self.text.index("α"))
        self.assertEqual(first["document_sha256"], self.snapshot["sources"][0]["evidence"]["sha256"])
        self.assertEqual(first["page_text_sha256"], json_digest(self.text))
        self.assertEqual(first["extractor"]["format"], "markdown")
        self.assertEqual(first["extractor"]["schema_version"], 1)
        self.assertTrue(first["extractor"]["phyaos_version"])
        self.assertEqual(report["claims_sha256"], json_digest({
            key: value for key, value in report.items() if key != "claims_sha256"
        }))
        annotations["claims"][1]["spans"].reverse()
        annotations["claims"].reverse()
        annotations["selected_target_ids"].reverse()
        self.assertEqual(report, freeze_paper_claims(self.snapshot, self.root, annotations,
                                                    expected_manifest_sha256=self.pin))
        annotations["claims"][0]["summary"] = "Different proposed interpretation."
        changed = freeze_paper_claims(self.snapshot, self.root, annotations, expected_manifest_sha256=self.pin)
        self.assertNotEqual(report["claims_sha256"], changed["claims_sha256"])

    def test_rejects_wrong_excerpt_coordinates_claims_and_selection_references(self):
        for alteration in (
            {"excerpt": "Result E = 4."}, {"ordinal": 2}, {"ordinal": True}, {"start": True},
            {"start": 1}, {"end": 500}, {"source_id": "another"}, {"document_path": "../article.md"},
        ):
            annotations = self.annotations()
            annotations["claims"][0]["spans"][0].update(alteration)
            with self.subTest(alteration=alteration), self.assertRaises(ValueError):
                freeze_paper_claims(self.snapshot, self.root, annotations, expected_manifest_sha256=self.pin)
        for alteration in (["absent"], ["result", "result"], [True]):
            annotations = self.annotations()
            annotations["selected_target_ids"] = alteration
            with self.subTest(alteration=alteration), self.assertRaises(ValueError):
                freeze_paper_claims(self.snapshot, self.root, annotations, expected_manifest_sha256=self.pin)
        for alteration in ({"kind": "scientifically_verified"}, {"status": "verified"}, {"spans": []}):
            annotations = self.annotations()
            annotations["claims"][0].update(alteration)
            with self.subTest(alteration=alteration), self.assertRaises(ValueError):
                freeze_paper_claims(self.snapshot, self.root, annotations, expected_manifest_sha256=self.pin)
        duplicated = self.annotations()
        duplicated["claims"].append(deepcopy(duplicated["claims"][0]))
        with self.assertRaisesRegex(ValueError, "claim IDs must be unique"):
            freeze_paper_claims(self.snapshot, self.root, duplicated, expected_manifest_sha256=self.pin)
        repeated_span = self.annotations()
        spans = repeated_span["claims"][0]["spans"]
        spans.extend(deepcopy(spans))
        with self.assertRaisesRegex(ValueError, "repeats a source span"):
            freeze_paper_claims(self.snapshot, self.root, repeated_span, expected_manifest_sha256=self.pin)

    def test_rechecks_bytes_even_if_extracted_spans_are_unchanged(self):
        annotations = self.annotations()
        self.path.write_bytes(self.path.read_bytes().replace(b"Synthetic", b"Different"))
        with self.assertRaisesRegex(ValueError, "evidence"):
            freeze_paper_claims(self.snapshot, self.root, annotations, expected_manifest_sha256=self.pin)
        resealed = self.freeze({"id": "article", "role": "manuscript", "path": "article.md"})
        for snapshot, pin in ((resealed, self.pin), (resealed, None), (resealed, "0" * 64)):
            with self.subTest(pin=pin), self.assertRaisesRegex(ValueError, "pin"):
                freeze_paper_claims(snapshot, self.root, annotations, expected_manifest_sha256=pin)

    def test_rejects_sources_without_extracted_text(self):
        (self.root / "invalid.txt").write_bytes(b"\xff\xfe")
        (self.root / "data.txt").write_text("Result E = 3.", encoding="utf-8")
        (self.root / "blank.txt").write_text("\n", encoding="utf-8")
        snapshot = self.freeze(
            {"id": "article", "role": "manuscript", "path": "article.md"},
            {"id": "remote", "role": "supplement", "doi": "10.1234/synthetic"},
            {"id": "invalid", "role": "supplement", "path": "invalid.txt"},
            {"id": "blank", "role": "supplement", "path": "blank.txt"},
            {"id": "data", "role": "data", "path": "data.txt"},
        )
        for source, path in (("invalid", "invalid.txt"), ("remote", "remote.txt"),
                             ("data", "data.txt"), ("blank", "blank.txt")):
            annotations = self.annotations()
            annotations["claims"][0]["spans"][0].update(source_id=source, document_path=path)
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "extracted"):
                freeze_paper_claims(snapshot, self.root, annotations,
                                    expected_manifest_sha256=snapshot["manifest_sha256"])

    @skipUnless(find_spec("pypdf"), "install pypdf for PDF source testing")
    def test_pdf_has_physical_page_and_parser_provenance(self):
        (self.root / "paper.pdf").write_bytes(synthetic_pdf())
        snapshot = self.freeze({"id": "paper", "role": "manuscript", "path": "paper.pdf"})
        pin = snapshot["manifest_sha256"]
        evidence = self.span("Synthetic paper text", text="Synthetic paper text", source="paper", path="paper.pdf")
        annotations = {"schema_version": 1, "selected_target_ids": [], "claims": [
            {"id": "paper-text", "kind": "research_problem", "summary": "Proposed problem.", "spans": [evidence]}
        ]}
        report = freeze_paper_claims(snapshot, self.root, annotations, expected_manifest_sha256=pin)
        self.assertEqual(report["selected_target_ids"], [])
        span = report["claims"][0]["spans"][0]
        self.assertEqual(span["ordinal"], 1)
        self.assertEqual(span["extractor"]["format"], "pdf")
        self.assertTrue(span["extractor"]["parser_version"])
        invalid = deepcopy(annotations)
        invalid["claims"][0]["spans"][0]["ordinal"] = 2
        with self.assertRaisesRegex(ValueError, "extracted"):
            freeze_paper_claims(snapshot, self.root, invalid, expected_manifest_sha256=pin)
