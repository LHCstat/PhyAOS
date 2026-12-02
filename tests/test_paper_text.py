from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from phyaos.paper_intake import freeze_paper_manifest, verify_paper_manifest
from phyaos.paper_text import extract_paper_text


def synthetic_pdf(*, overrides=None):
    content = b"BT /F1 12 Tf 18 40 Td (Synthetic paper text) Tj ET\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 2 /Kids [3 0 R 5 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Contents 4 0 R "
        b"/Resources << /Font << /F1 6 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Resources <<>> >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    file = BytesIO()
    file.write(b"%PDF-1.4\n")
    offsets = []
    for index, value in enumerate(objects, 1):
        offsets.append(file.tell())
        if overrides is not None:
            value = overrides.get(index, value)
        file.write(b"%d 0 obj\n" % index + value + b"\nendobj\n")
    xref = file.tell()
    file.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(offsets) + 1))
    for offset in offsets:
        file.write(b"%010d 00000 n \n" % offset)
    file.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(offsets) + 1, xref))
    return file.getvalue()


class PaperTextTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def freeze(self, *sources):
        return freeze_paper_manifest({"schema_version": 1, "sources": list(sources)}, self.root)

    def pdf_snapshot(self, data=None):
        path = self.root / "paper.pdf"
        path.write_bytes(synthetic_pdf() if data is None else data)
        return self.freeze({"id": "paper", "role": "manuscript", "path": "paper.pdf"})

    def test_extracts_real_pdf_text_and_preserves_blank_page_ordinal(self):
        snapshot = self.pdf_snapshot()
        report = extract_paper_text(snapshot, self.root, expected_sha256=snapshot["manifest_sha256"])
        self.assertEqual(report["manifest_sha256"], snapshot["manifest_sha256"])
        document = report["sources"][0]["documents"][0]
        self.assertEqual(document["sha256"], snapshot["sources"][0]["evidence"]["sha256"])
        if find_spec("pypdf") is None:
            self.assertEqual(document["status"], "dependency_unavailable")
            return
        self.assertEqual(document["format"], "pdf")
        self.assertEqual(document["status"], "extracted")
        self.assertEqual([page["ordinal"] for page in document["pages"]], [1, 2])
        self.assertEqual(document["pages"][0]["text"].strip(), "Synthetic paper text")
        self.assertEqual(document["pages"][1], {"ordinal": 2, "status": "blank", "text": ""})
        self.assertTrue(document["parser_version"])

    def test_utf8_markdown_and_directory_documents_keep_separate_statuses(self):
        extras = self.root / "extras"
        extras.mkdir()
        (extras / "notes.md").write_bytes(b"\xef\xbb\xbf# Notes\r\nLine\r")
        (extras / "blank.txt").write_bytes(b" \t\n")
        (extras / "invalid.txt").write_bytes(b"\xff\xfe")
        (extras / "tables.csv").write_bytes(b"id,value\n1,2\n")
        (self.root / "data.txt").write_text("Exclude data role", encoding="utf-8")
        snapshot = self.freeze(
            {"id": "paper", "role": "manuscript", "doi": "10.1234/example"},
            {"id": "supplement", "role": "supplement", "path": "extras"},
            {"id": "data", "role": "data", "path": "data.txt"},
        )
        paper, supplement = extract_paper_text(snapshot, self.root)["sources"]
        self.assertEqual(paper, {"id": "paper", "role": "manuscript", "status": "reference_only", "documents": []})
        self.assertEqual(supplement["status"], "partial")
        documents = {item["path"]: item for item in supplement["documents"]}
        self.assertEqual(documents["extras/notes.md"]["pages"][0]["text"], "# Notes\nLine\n")
        self.assertEqual(documents["extras/blank.txt"]["status"], "blank")
        self.assertEqual(documents["extras/invalid.txt"]["status"], "invalid")
        self.assertEqual(documents["extras/tables.csv"]["status"], "unsupported")

    def test_changes_between_manifest_verification_and_extraction_are_rejected(self):
        path = self.root / "paper.txt"
        path.write_text("Before", encoding="utf-8")
        snapshot = self.freeze({"id": "paper", "role": "manuscript", "path": "paper.txt"})

        def change_after_verification(*args, **kwargs):
            verified = verify_paper_manifest(*args, **kwargs)
            path.write_text("Alterd", encoding="utf-8")
            return verified

        with patch("phyaos.paper_text.verify_paper_manifest", side_effect=change_after_verification):
            with self.assertRaisesRegex(ValueError, "SHA-256.*paper.txt"):
                extract_paper_text(snapshot, self.root)

    def test_pdf_parser_missing_is_explicit(self):
        snapshot = self.pdf_snapshot()
        with patch.dict(sys.modules, {"pypdf": None}):
            source = extract_paper_text(snapshot, self.root)["sources"][0]
        self.assertEqual(source["status"], "dependency_unavailable")
        self.assertEqual(source["documents"][0]["pages"], [])

    def test_rechecks_path_before_consuming_snapshot_bytes(self):
        path = self.root / "paper.txt"
        path.write_text("Frozen", encoding="utf-8")
        snapshot = self.freeze({"id": "paper", "role": "manuscript", "path": "paper.txt"})
        original = Path.resolve

        def redirect(path, *args, **kwargs):
            if path.name == "paper.txt":
                return self.root.parent / "outside.txt"
            return original(path, *args, **kwargs)

        with (patch("phyaos.paper_text.verify_paper_manifest", return_value=snapshot),
              patch.object(Path, "resolve", new=redirect)):
            with self.assertRaisesRegex(ValueError, "outside the intake root"):
                extract_paper_text(snapshot, self.root)

    def test_encrypted_and_invalid_pdfs_have_no_extracted_pages(self):
        snapshot = self.pdf_snapshot(b"invalid PDF bytes")
        if find_spec("pypdf") is None:
            self.assertEqual(extract_paper_text(snapshot, self.root)["sources"][0]["status"], "dependency_unavailable")
            return
        from pypdf import PdfWriter

        bad_pdf = extract_paper_text(snapshot, self.root)["sources"][0]["documents"][0]
        self.assertEqual((bad_pdf["status"], bad_pdf["pages"]), ("invalid", []))
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.encrypt("synthetic-key")
        encrypted = BytesIO()
        writer.write(encrypted)
        snapshot = self.pdf_snapshot(encrypted.getvalue())
        document = extract_paper_text(snapshot, self.root)["sources"][0]["documents"][0]
        self.assertEqual((document["status"], document["pages"]), ("encrypted", []))

    @skipUnless(find_spec("pypdf"), "install pypdf for PDF extraction tests")
    def test_malformed_page_tree_is_invalid_and_later_source_is_extracted(self):
        cases = {
            "missing root pages": {1: b"<< /Type /Catalog >>"},
            "null kids": {2: b"<< /Type /Pages /Count 0 /Kids null >>"},
            "non-page child": {2: b"<< /Type /Pages /Count 2 /Kids [3 0 R 6 0 R 5 0 R] >>"},
            "invalid parent": {5: b"<< /Type /Page /Parent 18 /MediaBox [0 0 100 100] >>"},
        }
        (self.root / "valid.pdf").write_bytes(synthetic_pdf())
        for case, overrides in cases.items():
            with self.subTest(case=case):
                (self.root / "broken.pdf").write_bytes(synthetic_pdf(overrides=overrides))
                snapshot = self.freeze(
                    {"id": "broken", "role": "manuscript", "path": "broken.pdf"},
                    {"id": "valid", "role": "supplement", "path": "valid.pdf"},
                )
                broken, valid = extract_paper_text(snapshot, self.root)["sources"]
                document = broken["documents"][0]
                self.assertEqual((broken["status"], document["status"], document["pages"]),
                                 ("invalid", "invalid", []))
                self.assertEqual(valid["documents"][0]["pages"][0]["text"].strip(), "Synthetic paper text")

    @skipUnless(find_spec("pypdf"), "install pypdf for PDF extraction tests")
    def test_malformed_page_objects_are_invalid_without_dropping_good_page(self):
        for malformed in (b"/Contents 18", b"/Contents [4 0 R 18]", b"/Resources 18", b"/Resources 99 0 R"):
            with self.subTest(entry=malformed):
                page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] " + malformed + b" >>"
                snapshot = self.pdf_snapshot(synthetic_pdf(overrides={5: page}))
                document = extract_paper_text(snapshot, self.root)["sources"][0]["documents"][0]
                self.assertEqual(document["status"], "partial")
                self.assertEqual(document["pages"][0]["text"].strip(), "Synthetic paper text")
                self.assertEqual(document["pages"][1], {"ordinal": 2, "status": "invalid", "text": ""})

    @skipUnless(find_spec("pypdf"), "install pypdf for PDF extraction tests")
    def test_inherited_resources_and_content_stream_array_extract_normally(self):
        snapshot = self.pdf_snapshot(synthetic_pdf(overrides={
            2: b"<< /Type /Pages /Count 2 /Kids [3 0 R 5 0 R] /Resources << /Font << /F1 6 0 R >> >> >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Contents [4 0 R] >>",
        }))
        document = extract_paper_text(snapshot, self.root)["sources"][0]["documents"][0]
        self.assertEqual(document["status"], "extracted")
        self.assertEqual(document["pages"][0]["text"].strip(), "Synthetic paper text")

    @skipUnless(find_spec("pypdf"), "install pypdf for PDF extraction tests")
    def test_system_read_error_is_not_reported_as_an_invalid_pdf(self):
        snapshot = self.pdf_snapshot()
        with (patch("pypdf.PdfReader", side_effect=OSError("synthetic storage failure")),
              self.assertRaisesRegex(OSError, "synthetic storage failure")):
            extract_paper_text(snapshot, self.root)
