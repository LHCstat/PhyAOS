from copy import deepcopy
from decimal import localcontext
from hashlib import sha256
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from phyaos.paper_evaluation import evaluate_paper_attempt, freeze_paper_rubric


PAPER = "a" * 64
EVIDENCE = "b" * 64


def metric(identifier, *, required=True, unit="eV", target=0.3, tolerance=0.02):
    return {"id": identifier, "required": required, "unit": unit,
            "target": target, "absolute_tolerance": tolerance}


def rubric_for(*metrics):
    return {"schema_version": 1, "paper_manifest_sha256": PAPER, "metrics": list(metrics)}


def measured(identifier, value=0.3, *, unit="eV"):
    return {"metric_id": identifier, "status": "measured", "value": value, "unit": unit,
            "evidence_sha256": EVIDENCE}


def limited(identifier):
    return {"metric_id": identifier, "status": "resource_limit", "reason": "Configured solver memory cap",
            "evidence_sha256": EVIDENCE}


def attempt_for(rubric, *observations):
    return {"schema_version": 1, "attempt_id": "synthetic-attempt",
            "paper_manifest_sha256": PAPER, "rubric_sha256": rubric["rubric_sha256"],
            "measurements": list(observations)}


class PaperEvaluationTests(TestCase):
    def setUp(self):
        self.rubric = freeze_paper_rubric(rubric_for(
            metric("main"), metric("secondary"), metric("diagnostic", required=False),
        ))
        self.pin = self.rubric["rubric_sha256"]

    def assess(self, *observations):
        return evaluate_paper_attempt(self.rubric, attempt_for(self.rubric, *observations),
                                      expected_rubric_sha256=self.pin)

    def test_freeze_canonicalizes_digest_and_metric_order(self):
        spec = rubric_for(metric("z"), metric("a"))
        spec["paper_manifest_sha256"] = PAPER.upper()
        snapshot = freeze_paper_rubric(spec)
        self.assertEqual(snapshot["paper_manifest_sha256"], PAPER)
        self.assertEqual([item["id"] for item in snapshot["metrics"]], ["a", "z"])
        self.assertEqual(freeze_paper_rubric({**spec, "metrics": list(reversed(spec["metrics"]))}), snapshot)
        changed = rubric_for(metric("a"), metric("z", tolerance=0.03))
        self.assertNotEqual(freeze_paper_rubric(changed)["rubric_sha256"], snapshot["rubric_sha256"])

    def test_tolerance_is_inclusive_and_optional_metrics_are_reported(self):
        report = self.assess(measured("main", 0.32), measured("secondary", 0.28),
                             measured("diagnostic", 0.3, unit="meV"))
        self.assertEqual(report["status"], "fully")
        results = {row["metric_id"]: row for row in report["metrics"]}
        self.assertEqual(results["main"]["status"], "pass")
        self.assertEqual(results["main"]["absolute_error"], "0.02")
        self.assertEqual(results["main"]["evidence_sha256"], EVIDENCE)
        self.assertEqual(results["diagnostic"]["status"], "false")
        self.assertEqual(results["diagnostic"]["reason"], "unit_mismatch")
        self.assertIsNone(results["diagnostic"]["absolute_error"])

    def test_outcome_rules_disclose_missing_false_and_limited_metrics(self):
        cases = (
            ((measured("main"), limited("secondary")), "partially"),
            ((measured("main", 0.5), limited("secondary")), "failed"),
            ((limited("main"),), "resource_limit"),
            ((measured("diagnostic"),), "insufficient"),
            ((), "insufficient"),
        )
        for observations, overall in cases:
            with self.subTest(overall=overall):
                result = self.assess(*observations)
                self.assertEqual(result["status"], overall)
        rows = {row["metric_id"]: row for row in self.assess(limited("main"))["metrics"]}
        self.assertEqual(rows["main"]["status"], "resource_limit")
        self.assertEqual(rows["main"]["reason"], "Configured solver memory cap")
        self.assertEqual(rows["main"]["evidence_sha256"], EVIDENCE)
        self.assertEqual(rows["secondary"]["status"], "missing")
        self.assertIsNone(rows["secondary"]["evidence_sha256"])

    def test_rubric_and_attempt_bindings_reject_tampering(self):
        attempt = attempt_for(self.rubric, measured("main"))
        for field in ("paper_manifest_sha256", "rubric_sha256"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                evaluate_paper_attempt(self.rubric, {**attempt, field: "f" * 64},
                                       expected_rubric_sha256=self.pin)
        tampered = deepcopy(self.rubric)
        tampered["metrics"][1]["target"] = 8
        with self.assertRaises(ValueError):
            evaluate_paper_attempt(tampered, attempt, expected_rubric_sha256=self.pin)
        refrozen = freeze_paper_rubric(rubric_for(metric("main", target=8)))
        with self.assertRaisesRegex(ValueError, "pinned"):
            evaluate_paper_attempt(refrozen, attempt_for(refrozen), expected_rubric_sha256=self.pin)

    def test_rejects_invalid_rubrics_and_measurements(self):
        for bad in (
            rubric_for(), rubric_for(metric("x", required=False)), rubric_for(metric("x"), metric("x")),
            rubric_for(metric("x", target=True)), rubric_for(metric("x", target=float("inf"))),
            rubric_for(metric("x", tolerance=-0.1)), rubric_for(metric("x", unit=" eV ")),
        ):
            with self.subTest(rubric=bad), self.assertRaises(ValueError):
                freeze_paper_rubric(bad)
        for rows in (
            (measured("unapproved"),), (measured("main"), measured("main")),
            (measured("main", True),), (measured("main", float("nan")),),
            ({**measured("main"), "evidence_sha256": "reference-without-pin"},),
            ({**measured("main"), "target": 0.3},), ({**limited("main"), "value": 0.3},),
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.assess(*rows)

    def test_attempt_order_is_insignificant_and_extreme_error_is_json_safe(self):
        forward = self.assess(measured("main"), limited("secondary"))
        backward = self.assess(limited("secondary"), measured("main"))
        self.assertEqual(forward, backward)
        rubric = freeze_paper_rubric(rubric_for(metric("x", target=1e308)))
        with localcontext() as context:
            context.prec = 1
            context.Emax = 10
            report = evaluate_paper_attempt(rubric, attempt_for(rubric, measured("x", -1e308)),
                                           expected_rubric_sha256=rubric["rubric_sha256"])
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["metrics"][0]["absolute_error"], "2E+308")
        json.dumps(report, allow_nan=False)

    def test_opt_in_verifies_original_bytes_once_per_digest_for_all_supplied_metrics(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            measurements = b"\xff\x00synthetic log line\r\n"
            diagnostic = b"separate optional result"
            shared_digest = sha256(measurements).hexdigest()
            optional_digest = sha256(diagnostic).hexdigest()
            (root / shared_digest).write_bytes(measurements)
            (root / optional_digest).write_bytes(diagnostic)
            rows = ({**measured("main", 0.32), "evidence_sha256": shared_digest.upper()},
                    {**limited("secondary"), "evidence_sha256": shared_digest},
                    {**measured("diagnostic", 99), "evidence_sha256": optional_digest})
            legacy = self.assess(*rows)
            verified = evaluate_paper_attempt(self.rubric, attempt_for(self.rubric, *rows),
                                              expected_rubric_sha256=self.pin, evidence_root=root)
        self.assertNotIn("evidence_verification", legacy)
        self.assertEqual(verified, {**legacy, "evidence_verification": {"mode": "local_sha256", "files": 2}})
        self.assertEqual(verified["status"], "partially")

    def test_requested_evidence_rejects_missing_changed_or_nonregular_payload(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = b"synthetic optional diagnostics"
            digest = sha256(data).hexdigest()
            path = root / digest
            attempt = attempt_for(self.rubric, {**limited("diagnostic"), "evidence_sha256": digest})
            with self.assertRaisesRegex(ValueError, "diagnostic.*Cannot access"):
                evaluate_paper_attempt(self.rubric, attempt, expected_rubric_sha256=self.pin, evidence_root=root)
            path.write_bytes(data.swapcase())
            with self.assertRaisesRegex(ValueError, "diagnostic.*SHA-256"):
                evaluate_paper_attempt(self.rubric, attempt, expected_rubric_sha256=self.pin, evidence_root=root)
            path.unlink()
            path.mkdir()
            with self.assertRaisesRegex(ValueError, "diagnostic.*regular file"):
                evaluate_paper_attempt(self.rubric, attempt, expected_rubric_sha256=self.pin, evidence_root=root)

    def test_rejects_redirected_path_and_reparse_point_before_hashing(self):
        with TemporaryDirectory() as folder:
            sandbox = Path(folder).resolve()
            root = sandbox / "evidence"
            root.mkdir()
            data = b"synthetic evidence"
            digest = sha256(data).hexdigest()
            path = root / digest
            path.write_bytes(data)
            attempt = attempt_for(self.rubric, {**measured("main"), "evidence_sha256": digest})
            original_resolve, original_lstat = Path.resolve, Path.lstat

            def redirect(selected, *args, **kwargs):
                return sandbox / digest if selected == path else original_resolve(selected, *args, **kwargs)

            with patch.object(Path, "resolve", new=redirect), self.assertRaisesRegex(ValueError, "redirected"):
                evaluate_paper_attempt(self.rubric, attempt, expected_rubric_sha256=self.pin, evidence_root=root)
            for link in (root, path):
                def reparse(selected):
                    info = original_lstat(selected)
                    return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT) \
                        if selected == link else info

                with self.subTest(link=link), patch.object(Path, "lstat", new=reparse), \
                        self.assertRaisesRegex(ValueError, "link or reparse point"):
                    evaluate_paper_attempt(self.rubric, attempt, expected_rubric_sha256=self.pin, evidence_root=root)

    def test_valid_empty_evidence_root_discloses_zero_checked_files(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            attempt = attempt_for(self.rubric)
            verified = evaluate_paper_attempt(self.rubric, attempt, expected_rubric_sha256=self.pin, evidence_root=root)
            self.assertEqual(verified["evidence_verification"], {"mode": "local_sha256", "files": 0})
            self.assertEqual(verified["status"], "insufficient")
            for invalid in (root / "missing", Path(__file__)):
                with self.subTest(root=invalid), self.assertRaisesRegex(ValueError, "evidence root"):
                    evaluate_paper_attempt(self.rubric, attempt, expected_rubric_sha256=self.pin,
                                           evidence_root=invalid)

    def test_accepts_directory_alias_only_when_it_has_the_same_filesystem_identity(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            alias, canonical = workspace / "short-name", workspace / "canonical-name"
            alias.mkdir()
            canonical.mkdir()
            evidence = b"verified source bytes"
            digest = sha256(evidence).hexdigest()
            (canonical / digest).write_bytes(evidence)
            attempt = attempt_for(self.rubric, {**measured("main"), "evidence_sha256": digest})
            original_resolve, original_lstat = Path.resolve, Path.lstat
            identity = alias.lstat()

            def resolve(path, *args, **kwargs):
                return canonical if path == alias else original_resolve(path, *args, **kwargs)

            def same_directory_stat(path):
                return identity if path == canonical else original_lstat(path)

            with patch.object(Path, "resolve", new=resolve):
                with self.assertRaisesRegex(ValueError, "direct directory path"):
                    evaluate_paper_attempt(self.rubric, attempt, expected_rubric_sha256=self.pin, evidence_root=alias)
                with patch.object(Path, "lstat", new=same_directory_stat):
                    report = evaluate_paper_attempt(self.rubric, attempt, expected_rubric_sha256=self.pin,
                                                    evidence_root=alias)
            self.assertEqual(report["evidence_verification"], {"mode": "local_sha256", "files": 1})
