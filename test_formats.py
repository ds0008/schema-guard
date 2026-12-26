import unittest

from validation import FieldRule, to_json_schema, validate_payload


class StringFormatTests(unittest.TestCase):
    def test_trimmed_strings_keep_their_spelling(self):
        for kind, value in (
            ("email", "a.b+news@example.org"),
            ("date", "2024-02-29"),
            ("datetime", "2024-02-29T12:30:59Z"),
            ("datetime", "2025-01-01T00:00:00.123+05:30"),
            ("uuid", "123E4567-E89B-12D3-A456-426614174000"),
        ):
            with self.subTest(kind=kind, value=value):
                schema = {"v": FieldRule(str, format=kind)}
                result = validate_payload({"v": f" {value} "}, schema)
                self.assertEqual(result, (True, {"v": value}))

    def test_format_errors_include_the_nested_path(self):
        cases = {
            "email": ["a@@b.co", "a..b@example.org", "a@-x.org", "a b@example.org", "a@"],
            "date": ["2023-02-29", "20240101", "2024-02-29T10:00:00Z"],
            "datetime": ["2023-02-29T10:00:00Z", "2024-03-01T24:00:00Z",
                         "2024-01-01T12:00:00+01:60", "2024-01-01T12:00:00", "2024-01-01"],
            "uuid": ["0" * 32, "z" * 36, "not-a-uuid"],
        }
        for kind, values in cases.items():
            schema = {"values": FieldRule(list, items=FieldRule(str, format=kind))}
            for value in values + [""]:
                with self.subTest(kind=kind, value=value):
                    ok, body = validate_payload({"values": [value]}, schema)
                    self.assertFalse(ok)
                    self.assertEqual(body["error"]["details"], [
                        {"field": "values[0]", "issue": f"invalid_{kind}"}
                    ])

    def test_invalid_configuration(self):
        with self.assertRaises(ValueError):
            FieldRule(int, format="date")
        with self.assertRaises(ValueError):
            FieldRule(str, format="unknown")

    def test_optional_and_mixed_types(self):
        schema = {"v": FieldRule((str, int), required=False, format="date")}
        for payload in ({}, {"v": None}):
            self.assertEqual(validate_payload(payload, schema), (True, {}))
        self.assertEqual(validate_payload({"v": 7}, schema), (True, {"v": 7}))
        self.assertFalse(validate_payload({"v": "bad"}, schema)[0])

    def test_export_uses_json_schema_names(self):
        schema = {kind: FieldRule(str, format=kind) for kind in ("email", "date", "datetime", "uuid")}
        props = to_json_schema(schema)["properties"]
        self.assertEqual({k: v["format"] for k, v in props.items()}, {
            "email": "email", "date": "date", "datetime": "date-time", "uuid": "uuid"
        })
