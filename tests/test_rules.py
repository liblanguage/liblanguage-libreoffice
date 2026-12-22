#!/usr/bin/env python3
"""Tests of extension/ll_rules.py (no LibreOffice needed)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "extension"))

import ll_rules as ll  # noqa: E402


def info(full_id, off=False, picky=False, spelling=False, category="CAT"):
    return SimpleNamespace(
        id=ll.base_id(full_id), full_id=full_id, name="name of " + full_id,
        category_id=category, category_name="Category", default_off=off, picky=picky,
        is_spelling=spelling, unsupported=None)


INFOS = [
    info("ON"), info("MIXED[1]"), info("MIXED[2]", off=True),
    info("OFF[1]", off=True), info("OFF[2]", off=True), info("OFF2", off=True),
    info("PICKY", picky=True), info("SPELLING", spelling=True),
]


class SettingsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = str(Path(temporary.name) / "user" / "rules.json")
        self.settings = ll.Settings(self.path)

    def options(self, language="es"):
        return self.settings.check_options(language, lambda: INFOS)

    def used(self, language="es"):
        return {rule.id for rule in self.settings.rules(language, INFOS)
                if self.settings.is_used(language, rule)}

    def choose(self, **choices):
        rules = {rule.id: rule for rule in self.settings.rules("es", INFOS)}
        self.settings.choose("es", [(rules[rid], used) for rid, used in choices.items()])

    def test_defaults(self):
        self.assertEqual(self.used(), {"ON", "MIXED"})
        self.assertEqual(self.options(), {})

    def test_disable(self):
        self.choose(ON=False)
        self.assertEqual(self.used(), {"MIXED"})
        self.assertEqual(self.options(), {"exclude_rules": ["ON"]})
        self.assertEqual(self.options("en"), {})
        self.choose(ON=True)
        self.assertEqual(self.options(), {})

    def test_enable(self):
        self.choose(OFF=True, ON=False)
        self.assertEqual(self.used(), {"MIXED", "OFF"})
        self.assertEqual(self.options(), {
            "exclude_rules": ["MIXED[2]", "OFF2", "ON", "PICKY"],
            "include_disabled": True, "include_picky": True})
        self.choose(OFF=False, ON=True)
        self.assertEqual(self.options(), {})

    def test_saved(self):
        self.choose(PICKY=True, ON=False)
        self.settings.ignore("MIXED[1]", "es")
        self.settings = ll.Settings(self.path)
        self.assertEqual(self.used(), {"PICKY"})
        self.settings.reset_ignored()     # keeps the choices of the page
        self.settings = ll.Settings(self.path)
        self.assertEqual(self.used(), {"MIXED", "PICKY"})

    def test_ignored(self):
        self.settings.ignore("ON[3]", "")
        self.settings.ignore("WORD_OF_A_LIST", "es")
        self.assertEqual(self.used(), {"MIXED"})
        self.assertEqual(self.used("en"), {"MIXED"})
        self.assertEqual(self.settings.rules("es", INFOS)[-1],
                         ll.Rule("WORD_OF_A_LIST", "WORD_OF_A_LIST", "", "", True))
        self.choose(ON=True, WORD_OF_A_LIST=True)
        self.assertEqual(self.settings.ignored("es"), set())
        self.assertEqual(self.used(), {"ON", "MIXED"})

    def test_not_changed(self):
        """An ignored rule that the page leaves alone is not disabled too."""
        self.settings.ignore("ON", "es")
        self.choose(ON=False)
        self.settings.reset_ignored()
        self.assertIn("ON", self.used())

    def test_category(self):
        rules = ll.group_rules(INFOS)
        self.settings.choose("es", [(rule, False) for rule in rules], [("CAT", False)])
        self.settings = ll.Settings(self.path)
        self.assertEqual(self.settings.disabled_categories("es"), {"CAT"})
        # Rules of a new version: one in the category and one in another.
        infos = INFOS + [info("NEW"), info("OTHER", category="CAT2")]
        used = {rule.id for rule in self.settings.rules("es", infos)
                if self.settings.is_used("es", rule)}
        self.assertEqual(used, {"OTHER"})
        excluded = self.settings.check_options("es", lambda: infos)
        self.assertEqual(set(excluded), {"exclude_rules"})
        self.assertIn("NEW", excluded["exclude_rules"])
        self.assertNotIn("OTHER", excluded["exclude_rules"])
        self.assertEqual(self.options("en"), {})

        self.choose(MIXED=True)      # an exception, without its optional rule
        self.assertEqual(self.used(), {"MIXED"})
        self.assertEqual(self.options(), {"exclude_rules": ["OFF", "OFF2", "ON", "PICKY"]})
        self.choose(OFF=True)
        self.assertEqual(self.used(), {"MIXED", "OFF"})
        self.assertEqual(self.options(), {
            "exclude_rules": ["MIXED[2]", "OFF2", "ON", "PICKY"],
            "include_disabled": True, "include_picky": True})

        self.settings.choose("es", [(rule, rule.default) for rule in rules], [("CAT", True)])
        self.assertEqual(self.used(), {"ON", "MIXED"})
        self.assertEqual(self.options(), {})
        # The exceptions were forgotten.
        self.settings.choose("es", [], [("CAT", False)])
        self.assertEqual(self.used(), set())

    def test_old_and_damaged_files(self):
        path = Path(self.path)
        path.parent.mkdir()
        path.write_text(json.dumps({"version": 1, "global": [], "languages": {"es": ["ON"]}}))
        self.assertEqual(ll.Settings(self.path).ignored("es"), {"ON"})
        for text in ("{", "[]", '{"global": 3, "languages": [], "enabled": {"es": "x"}}'):
            path.write_text(text)
            self.settings = ll.Settings(self.path)
            self.assertEqual(self.used(), {"ON", "MIXED"}, text)


if __name__ == "__main__":
    unittest.main()
