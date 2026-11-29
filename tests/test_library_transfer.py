"""Перенос идей Библиотеки: экспорт, валидация файла и импорт без инстансов."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from algo import library_transfer as transfer  # noqa: E402
from algo.robot_store import RobotStore  # noqa: E402
from web import library_api  # noqa: E402


def bundle(*templates: dict, specs=None) -> dict:
    return {
        "format": transfer.FORMAT,
        "version": transfer.VERSION,
        "specs": specs if specs is not None else [],
        "templates": list(templates),
    }


class TestLibraryTransfer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = RobotStore(Path(self.tmp.name) / "robots.db")
        self.store.init_db()

    def _template(self, tid="prostushka-master", **overrides):
        data = {
            "id": tid, "spec_id": "prostushka", "name": "Простушка · мастер",
            "instrument": "CNY", "params": {"ma_window": 200},
            "description": "Идея: тренд на открытии",
            "schedule": {"times": ["13:50"], "weekdays": [0, 1], "command": "старая"},
        }
        data.update(overrides)
        return self.store.create_template(data)

    def test_export_bundle_has_clean_params_and_no_volatile_fields(self):
        self._template()
        exported = transfer.export_bundle(self.store)
        self.assertEqual(exported["format"], "algo-ideas")
        self.assertTrue(exported["specs"])
        item = exported["templates"][0]
        self.assertEqual(item["schedule"], {"times": ["13:50"], "weekdays": [0, 1]})
        self.assertNotIn("version", item)
        self.assertNotIn("deployments", item)
        self.assertIn("ma_window", item["params"])

    def test_parse_bundle_rejects_bad_format_and_keeps_valid(self):
        _, _, errors = transfer.parse_bundle({"format": "other", "version": 1})
        self.assertTrue(errors)
        templates, descriptions, errors = transfer.parse_bundle(bundle(
            {"spec_id": "prostushka", "name": "Хороший"},
            {"spec_id": "unknown", "name": "Плохой"},
            specs=[{"id": "prostushka", "description": "описание"},
                   {"id": "no-such-spec", "description": "мусор"}],
        ))
        self.assertEqual(len(templates), 1)
        self.assertEqual(len(descriptions), 1)
        self.assertEqual(len(errors), 2)

    def test_import_copy_does_not_touch_original(self):
        original = self._template()
        item = transfer.export_bundle(self.store)["templates"][0]
        result = library_api.import_library(
            {"bundle": bundle(item), "mode": "copy", "descriptions": False},
            self.store)
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["created"]), 1)
        self.assertNotEqual(result["created"][0]["id"], original["id"])
        self.assertEqual(result["created"][0]["origin_template_id"], original["id"])
        self.assertEqual(self.store.get_template(original["id"])["name"],
                         original["name"])

    def test_import_update_bumps_version_on_same_template(self):
        original = self._template()
        item = transfer.export_bundle(self.store)["templates"][0]
        item["name"] = "Новое имя идеи"
        result = library_api.import_library(
            {"bundle": bundle(item), "mode": "update", "descriptions": False},
            self.store)
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["updated"]), 1)
        after = self.store.get_template(original["id"])
        self.assertEqual(after["version"], original["version"] + 1)
        self.assertEqual(after["name"], "Новое имя идеи")
        self.assertIsNone(self.store.get_template("новое-имя-идеи"))

    def test_import_applies_descriptions_and_reports_partial_errors(self):
        self._template()
        item = transfer.export_bundle(self.store)["templates"][0]
        result = library_api.import_library({"bundle": bundle(
            item, {"spec_id": "prostushka", "name": ""},
            specs=[{"id": "prostushka", "description": "Идея из файла"}])},
            self.store)
        self.assertEqual(result["descriptions"], 1)
        self.assertEqual(len(result["created"]), 1)
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(self.store.get_algorithm_description("prostushka"),
                         "Идея из файла")


if __name__ == "__main__":
    unittest.main()
