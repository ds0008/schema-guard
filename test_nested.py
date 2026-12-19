import json
import unittest

from validation import FieldRule, validate_payload, to_json_schema


class NestedTests(unittest.TestCase):
    schema = {
        "address": FieldRule(dict, fields={"zip": FieldRule(str, min_length=2)}),
        "lines": FieldRule(list, items=FieldRule(int, min_value=1), min_items=1, max_items=2),
    }

    def test_clean(self):
        ok, data = validate_payload({"address": {"zip": " 01 "}, "lines": [1]}, self.schema)
        self.assertTrue(ok)
        self.assertEqual(data["address"]["zip"], "01")

    def test_paths(self):
        ok, body = validate_payload({"address": {"zip": "x"}, "lines": [False, 0]}, self.schema)
        self.assertFalse(ok)
        self.assertEqual(
            [d["field"] for d in body["error"]["details"]], ["address.zip", "lines[0]", "lines[1]"]
        )

    def test_limits(self):
        for values in ([], [1, 2, 3]):
            self.assertFalse(
                validate_payload({"lines": values}, {"lines": self.schema["lines"]})[0]
            )
        ok, body = validate_payload({"address": {}, "lines": [1]}, self.schema, max_depth=0)
        self.assertFalse(ok)
        self.assertEqual(body["error"]["details"][0]["issue"], "max_depth_exceeded")

    def test_export(self):
        rules = dict(self.schema, amount=FieldRule((int, float), required=False, max_value=9))
        exported = to_json_schema(rules)
        self.assertEqual(exported["required"], ["address", "lines"])
        props = exported["properties"]
        self.assertEqual(props["lines"]["items"], {"type": "integer", "minimum": 1})
        self.assertEqual(props["amount"]["maximum"], 9)
        self.assertEqual(props["address"]["properties"]["zip"]["minLength"], 2)
        self.assertEqual(
            json.dumps(exported), json.dumps(to_json_schema(dict(reversed(list(rules.items())))))
        )
