import importlib
import importlib.util
import unittest


def manifest(**overrides):
    return {
        "schema_version": 1,
        "name": "scale-value",
        "description": "Scale a value by two.",
        "input_schema": {"type": "number"},
        "output_schema": {"type": "number"},
        "permissions": ["json-stdio"],
        **overrides,
    }


def cases(*, train_input=1, holdout_input=2):
    return {
        "schema_version": 1,
        "train": [{"id": "train-1", "input": train_input, "expected": 2}],
        "holdout": [{"id": "holdout-1", "input": holdout_input, "expected": 4}],
    }


@unittest.skipUnless(importlib.util.find_spec("jsonschema"), "install the tools extra")
class ToolContractTests(unittest.TestCase):
    def setUp(self):
        self.contract = importlib.import_module("phyaos.tool_contract")

    def test_manifest_normalizes_description_and_preserves_tags(self):
        document = manifest(description="  Scale a value by two.  ", tags=["numbers"])
        self.assertEqual(self.contract.parse_manifest(document), manifest(tags=["numbers"]))

    def test_manifest_rejects_invalid_fields(self):
        invalid = {
            "schema_version": True,
            "name": "Scale_Value",
            "description": "  ",
            "permissions": ["json-stdio", "network"],
            "input_schema": {"type": "invalid"},
            "output_schema": {"$schema": "http://json-schema.org/draft-07/schema#"},
            "tags": [1],
        }
        for field, value in invalid.items():
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                self.contract.parse_manifest(manifest(**{field: value}))
        with self.assertRaisesRegex(ValueError, "unexpected"):
            self.contract.parse_manifest(manifest(unexpected=0))

    def test_local_definitions_and_schema_anchors_resolve(self):
        schema = {
            "$id": "urn:tool-contract:scale",
            "$defs": {"positive": {"$anchor": "positive", "type": "number", "minimum": 1}},
            "type": "object",
            "properties": {"left": {"$ref": "#/$defs/positive"}, "right": {"$ref": "#positive"}},
        }
        parsed = self.contract.parse_manifest(manifest(input_schema=schema))
        self.contract.validate_value(parsed["input_schema"], {"left": 2, "right": 3}, "input")
        with self.assertRaisesRegex(ValueError, "input.*left"):
            self.contract.validate_value(schema, {"left": 0, "right": 3}, "input")

    def test_references_are_checked_even_in_unused_definitions(self):
        for keyword, reference in (
            ("$ref", "https://example.invalid/remote-schema"),
            ("$dynamicRef", "file:///private/schema.json"),
            ("$ref", "#/$defs/missing"),
            ("$ref", "#no-anchor"),
            ("$ref", "#/title"),
        ):
            with self.subTest(reference=reference):
                schema = {"title": "ordinary text", "$defs": {"unused": {keyword: reference}}}
                with self.assertRaisesRegex(ValueError, "input_schema.*reference"):
                    self.contract.parse_manifest(manifest(input_schema=schema))
                with self.assertRaisesRegex(ValueError, "input.*reference"):
                    self.contract.validate_value(schema, {}, "input")

    def test_ref_text_inside_json_data_is_not_a_schema_reference(self):
        schema = {"const": {"$ref": "https://example.invalid/ordinary-data"}}
        self.contract.parse_manifest(manifest(input_schema=schema))
        self.contract.validate_value(schema, {"$ref": "https://example.invalid/ordinary-data"}, "input")

    def test_embedded_resources_resolve_without_retrieval(self):
        for identifier in ("numbers", "https://json-schema.org/draft/2020-12/schema"):
            with self.subTest(identifier=identifier):
                schema = {
                    "$id": "https://example.invalid/root",
                    "$defs": {"numbers": {"$id": identifier, "type": "number"}},
                    "$ref": identifier,
                }
                self.contract.parse_manifest(manifest(input_schema=schema))
                self.contract.validate_value(schema, 2, "input")
                with self.assertRaisesRegex(ValueError, "input.*number"):
                    self.contract.validate_value(schema, True, "input")

    def test_validate_requires_finite_json_with_string_object_keys(self):
        self.contract.validate_value(True, {"array": [0, False, None]}, "result")
        for value in ({"array": [float("nan")]}, float("inf"), {1: 2}, (1, 2)):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "result.*JSON"):
                self.contract.validate_value(True, value, "result")

    def test_cases_require_both_splits_and_unique_ids(self):
        document = cases()
        self.assertEqual(self.contract.parse_cases(document, manifest()), document)
        document["holdout"][0]["id"] = "train-1"
        with self.assertRaisesRegex(ValueError, "duplicate.*train-1"):
            self.contract.parse_cases(document, manifest())
        document["holdout"] = []
        with self.assertRaisesRegex(ValueError, "holdout.*nonempty"):
            self.contract.parse_cases(document, manifest())

    def test_cases_validate_both_input_and_expected_output(self):
        document = cases()
        document["holdout"][0]["expected"] = "not a number"
        with self.assertRaisesRegex(ValueError, "holdout.*expected"):
            self.contract.parse_cases(document, manifest())
        document["holdout"][0]["expected"] = 4
        document["train"][0]["input"] = True
        with self.assertRaisesRegex(ValueError, "train.*input"):
            self.contract.parse_cases(document, manifest())

    def test_cases_reject_equivalent_inputs_across_splits(self):
        document = cases(train_input={"a": 1, "b": [0]}, holdout_input={"b": [-0.0], "a": 1.0})
        broad_manifest = manifest(input_schema=True)
        with self.assertRaisesRegex(ValueError, "holdout.*train"):
            self.contract.parse_cases(document, broad_manifest)
        document["holdout"][0]["input"]["a"] = True
        self.assertEqual(self.contract.parse_cases(document, broad_manifest), document)

    def test_json_equality_preserves_json_types_and_structure(self):
        equal = self.contract.json_equal
        self.assertTrue(equal({"x": [1, False], "y": None}, {"y": None, "x": [1.0, False]}))
        self.assertFalse(equal({"x": [1]}, {"x": [True]}))
        self.assertFalse(equal([1, 2], [2, 1]))
        self.assertFalse(equal([1], (1,)))


if __name__ == "__main__":
    unittest.main()
