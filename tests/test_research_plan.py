"""Public contract tests for executable research plans."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from phyaos.research_cli import run_research_command
from phyaos.research_plan import parse_plan, parse_task


def document(plan):
    return f"Check the model.\n\n```phyaos-plan\n{json.dumps(plan)}\n```\n"


def example_plan():
    return {
        "schema_version": 1,
        "project": "vacancy-study",
        "steps": [{"id": "collect", "action": "future-action"}],
    }


class ResearchPlanTests(unittest.TestCase):
    def test_preserves_description_and_expands_defaults(self):
        source = document(example_plan()).replace("\n", "\r\n")
        result = parse_plan(source + "\r\nReport the result.\r\n")
        self.assertEqual(result, {
            "schema_version": 1,
            "project": "vacancy-study",
            "description": "Check the model.\n\nReport the result.",
            "max_seconds": 300,
            "parallelism": 1,
            "steps": [{
                "id": "collect",
                "action": "future-action",
                "inputs": {},
                "after": [],
                "attempts": 1,
                "timeout": 60,
                "approval": False,
            }],
        })

    def test_normalizes_keys_dependencies_and_steps_without_reordering_arrays(self):
        plan = example_plan()
        plan["steps"] = [
            {"id": "summarize", "action": "report", "after": ["collect", "audit"],
             "inputs": {"z": [{"z": 0, "a": 1}, 4], "a": True}},
            {"id": "collect", "action": "collect"},
            {"id": "audit", "action": "verify"},
        ]
        reversed_order = deepcopy(plan)
        reversed_order["steps"].reverse()
        reversed_order["steps"][-1]["after"].reverse()
        self.assertEqual(parse_plan(document(plan)), parse_plan(document(reversed_order)))
        result = parse_plan(document(plan))
        self.assertEqual([s["id"] for s in result["steps"]], ["audit", "collect", "summarize"])
        step = result["steps"][-1]
        self.assertEqual(step["after"], ["audit", "collect"])
        self.assertEqual(list(step["inputs"]), ["a", "z"])
        self.assertEqual(list(step["inputs"]["z"][0]), ["a", "z"])
        self.assertEqual(step["inputs"]["z"][1], 4)

    def test_requires_exactly_one_closed_phyaos_plan_fence(self):
        good = document(example_plan())
        wrapper = "````markdown\n```phyaos-plan\n{}\n```\n````\n\n"
        self.assertTrue(parse_plan(wrapper + good)["description"].startswith(wrapper.strip()))
        for bad in (
            "The natural language goal alone.",
            wrapper,
            good + good,
            good.removesuffix("```\n"),
            good.replace("phyaos-plan", "json"),
        ):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "phyaos-plan"):
                parse_plan(bad)

    def test_rejects_duplicate_keys_nonfinite_numbers_and_non_objects(self):
        for raw in (
            '{"schema_version":1,"project":"x","project":"x","steps":[]}',
            '{"schema_version":1,"project":"x","steps":[{"id":"a","action":"x",'
            '"inputs":{"nested":{"key":1,"key":2}}}]}',
            '{"schema_version":1,"project":"x","steps":[{"id":"a","action":"x",'
            '"inputs":{"nested":[NaN]}}]}',
            '{"schema_version":1,"project":"x","steps":[{"id":"a","action":"x",'
            '"inputs":{"nested":[1e400]}}]}',
            '[]',
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_plan(f"```phyaos-plan\n{raw}\n```")

    def test_rejects_extra_and_missing_fields_and_invalid_identifiers(self):
        for key, value in (
            ("schema_version", True),
            ("schema_version", 2),
            ("project", "Bad Project"),
            ("project", ".."),
            ("project", "a" * 64),
            ("steps", {}),
            ("steps", []),
            ("description", "must come from surrounding Markdown"),
        ):
            plan = {**example_plan(), key: value}
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                parse_plan(document(plan))
        plan = example_plan()
        plan["steps"][0] = {"id": "one"}
        with self.assertRaisesRegex(ValueError, "action"):
            parse_plan(document(plan))
        for field, value in (("id", "Uppercase"), ("action", "not.a.name"), ("model", "codex")):
            plan = example_plan()
            plan["steps"][0][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                parse_plan(document(plan))

    def test_rejects_duplicate_and_missing_steps_and_dependency_cycles(self):
        for steps, message in (
            ([{"id": "a", "after": ["not-present"]}], "dependency"),
            ([{"id": "a"}, {"id": "a"}], "duplicate"),
            ([{"id": "a", "after": ["b", "b"]}, {"id": "b"}], "duplicate"),
            ([{"id": "a", "after": ["a"]}], "cycle"),
            ([{"id": "a", "after": ["b"]}, {"id": "b", "after": ["c"]},
              {"id": "c", "after": ["a"]}], "cycle"),
            ([{"id": "a", "after": "b"}, {"id": "b"}], "array"),
        ):
            plan = example_plan()
            plan["steps"] = [{"action": "run", **step} for step in steps]
            with self.subTest(steps=steps), self.assertRaisesRegex(ValueError, message):
                parse_plan(document(plan))

    def test_only_declared_direct_dependencies_can_supply_inputs_or_conditions(self):
        plan = example_plan()
        plan["steps"] += [
            {"id": "transform", "action": "fit", "after": ["collect"],
             "inputs": {"payload": [{"item": {"$step": "collect", "field": "data"}}]},
             "when": {"step": "collect", "field": "success", "equals": False}},
        ]
        step = parse_plan(document(plan))["steps"][1]
        self.assertEqual(step["inputs"]["payload"][0]["item"], {"$step": "collect", "field": "data"})
        self.assertIs(step["when"]["equals"], False)
        broken = deepcopy(plan)
        broken["steps"][1]["inputs"] = {"$step": "collect", "field": "data"}
        with self.assertRaisesRegex(ValueError, "inputs"):
            parse_plan(document(broken))
        for ref in (
            {"$step": "absent", "field": "value"},
            {"$step": "transform", "field": "value"},
            {"$step": "collect", "field": "results.values"},
            {"$step": "collect"},
            {"$step": "collect", "field": "value", "extra": 1},
        ):
            broken = deepcopy(plan)
            broken["steps"][1]["inputs"] = {"value": [ref]}
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                parse_plan(document(broken))
        for condition in (
            {"step": "transform", "field": "success", "equals": True},
            {"step": "collect", "field": "success"},
            {"step": "collect", "field": "status.done", "equals": True},
            {"step": "collect", "field": "success", "equals": True, "extra": True},
        ):
            broken = deepcopy(plan)
            broken["steps"][1]["when"] = condition
            with self.subTest(condition=condition), self.assertRaisesRegex(ValueError, "when"):
                parse_plan(document(broken))
        literal = {"$step": "literal-marker", "field": "literal-field"}
        plan["steps"][1]["when"]["equals"] = literal
        self.assertEqual(parse_plan(document(plan))["steps"][1]["when"]["equals"], literal)

    def test_rejects_invalid_budget_and_activation_types(self):
        for field, value in (
            ("parallelism", True), ("parallelism", 0), ("parallelism", 17),
            ("max_seconds", False), ("max_seconds", 0), ("max_seconds", 86401),
        ):
            plan = {**example_plan(), field: value}
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                parse_plan(document(plan))
        for field, value in (
            ("attempts", 0), ("attempts", 11), ("attempts", 1.1), ("attempts", True),
            ("timeout", 0), ("timeout", 86401), ("timeout", "10"),
            ("approval", 1), ("approval", "true"), ("inputs", []),
        ):
            plan = example_plan()
            plan["steps"][0][field] = value
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                parse_plan(document(plan))
        plan = {**example_plan(), "max_seconds": 0.1, "parallelism": 2}
        step, = plan["steps"]
        step.update(timeout=0.25, attempts=2, approval=True)
        result = parse_plan(document(plan))
        self.assertEqual((result["max_seconds"], result["steps"][0]["timeout"]), (0.1, 0.25))
        self.assertTrue(result["steps"][0]["approval"])

    def test_bounds_document_bytes_steps_and_nested_json(self):
        with self.assertRaisesRegex(ValueError, "size"):
            parse_plan("能" * 400_000 + document(example_plan()))
        plan = example_plan()
        plan["steps"] = [{"id": f"step{index}", "action": "run"} for index in range(129)]
        with self.assertRaisesRegex(ValueError, "steps"):
            parse_plan(document(plan))
        for count in (40, 1500):
            raw = '{"schema_version":1,"project":"x","steps":[{"id":"a","action":"run","inputs":{"x":'
            raw += "[" * count + "0" + "]" * count + "}}]}"
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "nest"):
                parse_plan(f"```phyaos-plan\n{raw}\n```")

    def test_rejects_unpaired_unicode_surrogates_in_inputs(self):
        plan = example_plan()
        plan["steps"][0]["inputs"] = {"metadata": ["\ud800"]}
        with self.assertRaisesRegex(ValueError, "Unicode"):
            parse_plan(document(plan))


class ResearchTaskTests(unittest.TestCase):
    def test_fhs_goals_freeze_reproduction_and_archive_verification(self):
        goals = (
            "Reproduce and verify FHS 2005.",
            "Please reproduce the FHS 2005 paper and verify the archive.",
            "# Reproduce FHS-2005",
            "复现并验证 FHS 2005。",
            "请复算 FHS 2005 并验算归档。",
        )
        for goal in goals:
            with self.subTest(goal=goal):
                plan = parse_task(f"\n{goal}\n")
                self.assertEqual(plan["description"], goal)
                self.assertEqual(plan["project"], "fhs-reproduction")
                reproduce, verify = plan["steps"]
                self.assertEqual(reproduce["action"], "reproduce")
                self.assertEqual(reproduce["inputs"], {"study": "fhs-2005"})
                self.assertEqual(verify["action"], "verify-reproduction")
                self.assertEqual(verify["after"], [reproduce["id"]])
                self.assertEqual(verify["inputs"], {"directory": {"$step": reproduce["id"], "field": "directory"}})

    def test_unknown_prose_requires_an_explicit_plan(self):
        for goal in (
            "Do not reproduce FHS 2005.",
            "Verify FHS 2005.",
            "Reproduce FHS 20050.",
            "Reproduce FHS 2005 and upload the archive.",
            "复现 FHS 2005，然后训练模型。",
            "```text\nReproduce FHS 2005.\n```",
            "    Reproduce FHS 2005.\n",
            "\t复现并验证 FHS 2005。\n",
            "Reproduce FHS 2005.\nThis file merely describes an example.",
        ):
            with self.subTest(goal=goal), self.assertRaisesRegex(ValueError, "phyaos-plan"):
                parse_task(goal)

    def test_explicit_plan_takes_precedence_and_errors_are_preserved(self):
        explicit = "Reproduce FHS 2005.\n\n" + document(example_plan())
        self.assertEqual(parse_task(explicit), parse_plan(explicit))
        with self.assertRaisesRegex(ValueError, "Invalid phyaos-plan JSON"):
            parse_task("Reproduce FHS 2005.\n\n```phyaos-plan\nnot-json\n```\n")
        with self.assertRaisesRegex(ValueError, "Unclosed phyaos-plan fence"):
            parse_task(explicit.removesuffix("```\n"))

    def test_research_cli_passes_the_natural_language_plan_to_the_workflow(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary)
            task = path / "goal.md"
            goal = "复现并验证 FHS 2005。"
            task.write_text(goal, encoding="utf-8-sig")
            arguments = SimpleNamespace(task=task, state_dir=path, approve=None, retry_interrupted=None)
            with patch("phyaos.research_cli.ResearchWorkflow") as workflow:
                run_research_command(arguments)
                workflow.assert_called_once_with(path)
                workflow.return_value.run.assert_called_once_with(
                    parse_task(goal), approve=None, retry_interrupted=None
                )


if __name__ == "__main__":
    unittest.main()
