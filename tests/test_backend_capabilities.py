import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from phyaos import backend_capabilities as capabilities
from phyaos.__main__ import main


class BackendCapabilitiesTests(unittest.TestCase):
    def test_every_adapter_reports_the_same_twelve_requested_capabilities(self):
        report = capabilities.backend_report()
        expected = {
            "read_only", "workspace_write", "structured_output", "code_execution", "permission_control",
            "timeout_cleanup", "autoresearch", "automatic_memory_handoff", "tool_generation", "tool_call",
            "scientific_workflow", "failure_resume",
        }
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual([backend["id"] for backend in report["backends"]], ["codex", "claude", "antigravity"])
        for backend in report["backends"]:
            self.assertEqual(set(backend["capabilities"]), expected)

    def test_historical_success_stays_scoped_to_the_version_and_scenario(self):
        for backend, version in {"codex": "0.166.0", "claude": "2.1.314", "antigravity": "1.5.20"}.items():
            profile = capabilities.backend_report(backend)["backends"][0]["capabilities"]
            record = profile["read_only"]["evidence"][0]
            self.assertEqual((record["kind"], record["result"], record["version"], record["platform"]),
                             ("historical_live", "passed", version, "Windows"))
            self.assertIn("examples/smoke.md", record["detail"])
            self.assertFalse(any(item["kind"] == "historical_live" for item in profile["timeout_cleanup"]["evidence"]))
            self.assertEqual(profile["failure_resume"]["support"], "unsupported")
        claude = capabilities.backend_report("claude")["backends"][0]["capabilities"]
        self.assertEqual(claude["autoresearch"]["evidence"][0]["result"], "partial")
        self.assertEqual(claude["code_execution"]["support"], "unsupported")

    def test_routing_respects_permission_scope_and_never_adds_a_backend(self):
        self.assertEqual(capabilities.backend_candidates(("structured_output",), allowed=("claude", "codex")),
                         ("claude", "codex"))
        self.assertEqual(capabilities.backend_candidates(("workspace_write",), permission="read-only"), ())
        self.assertEqual(capabilities.backend_candidates(("tool_call",), allow_conditional=True), ())
        self.assertEqual(capabilities.backend_candidates(allowed=()), ())
        self.assertEqual(capabilities.backend_candidates(allowed=("claude", "claude")), ("claude",))

    def test_routing_treats_optional_platform_capabilities_as_explicit(self):
        self.assertEqual(capabilities.backend_candidates(), ("codex", "claude"))
        self.assertEqual(capabilities.backend_candidates(allow_conditional=True), ("codex", "claude", "antigravity"))
        self.assertEqual(capabilities.backend_candidates(("autoresearch",), permission="workspace-write"), ())
        self.assertEqual(capabilities.backend_candidates(("autoresearch",), permission="workspace-write",
                                                        allow_conditional=True),
                         ("codex", "claude", "antigravity"))
        self.assertEqual(capabilities.backend_candidates(("code_execution",), permission="workspace-write",
                                                        allow_conditional=True), ("codex", "antigravity"))

    def test_routing_rejects_bad_capabilities_backends_and_permissions(self):
        for query, pattern in (
            ({"required": ("payment",)}, "capability"), ({"allowed": ("unregistered",)}, "backend"),
            ({"permission": "unrestricted"}, "permission"),
        ):
            with self.subTest(query=query), self.assertRaisesRegex(ValueError, pattern):
                capabilities.backend_candidates(**query)

    def test_routing_requires_an_actual_boolean_to_enable_conditional_support(self):
        for invalid in ("false", 1, None):
            with self.subTest(value=invalid), self.assertRaisesRegex(ValueError, "allow_conditional.*boolean"):
                capabilities.backend_candidates(("code_execution",), allowed=("codex",),
                                                allow_conditional=invalid)

    def test_reports_are_snapshots(self):
        response = capabilities.backend_report("claude")
        response["backends"][0]["capabilities"]["code_execution"]["support"] = "supported"
        self.assertEqual(capabilities.backend_candidates(("code_execution",), allowed=("claude",),
                                                        allow_conditional=True), ())


class BackendCliTests(unittest.TestCase):
    def command(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch("subprocess.Popen", side_effect=AssertionError):
            code = main(["backend", *arguments])
        self.assertEqual(err.getvalue(), "")
        return code, json.loads(out.getvalue())

    def test_static_reports_and_candidates_start_no_processes(self):
        code, report = self.command("show", "claude")
        self.assertEqual((code, report["backends"][0]["id"]), (0, "claude"))
        code, report = self.command("list")
        self.assertEqual((code, len(report["backends"])), (0, 3))
        code, report = self.command("candidates", "--allow", "claude", "--allow", "codex", "--require",
                                    "code_execution", "--permission", "workspace-write", "--allow-conditional")
        self.assertEqual((code, report["candidates"]), (0, ["codex"]))

    def test_doctor_only_resolves_existing_executables_and_does_not_claim_auth(self):
        with TemporaryDirectory() as directory:
            command = Path(directory) / ("agy.exe" if os.name == "nt" else "agy")
            command.write_text("offline placeholder", encoding="utf-8")
            command.chmod(0o700)
            with patch("phyaos.runtime.os.get_exec_path", return_value=[directory]):
                code, report = self.command("doctor", "antigravity")
                self.assertEqual(code, 0)
                found = report["backends"][0]
                self.assertEqual((found["status"], found["version"], found["authentication"]),
                                 ("found", None, "not_checked"))
                code, report = self.command("doctor", "codex")
                self.assertEqual((code, report["backends"][0]["status"]), (3, "unavailable"))
                code, report = self.command("doctor")
                self.assertEqual(code, 3)
                self.assertEqual([backend["status"] for backend in report["backends"]],
                                 ["unavailable", "unavailable", "found"])


if __name__ == "__main__":
    unittest.main()
