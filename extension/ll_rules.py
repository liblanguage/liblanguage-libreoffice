# -*- coding: utf-8 -*-
"""Which rules are used: the choices of the user and how to check with them.

There are three kinds of choices, kept in one JSON file for each user:

- ignored: "Ignore rule" in the context menu of Writer, for one language or for
  all of them. LibreOffice forgets them when a document is checked again
  (resetIgnoreRules).
- disabled categories: the options page, for each language. Also for the rules
  that a new version adds to them.
- disabled and enabled: the options page, for each language. "enabled" are
  rules that liblanguage does not use unless asked, or that are used although
  their category is disabled.

A choice is about a rule id, which can be a group of rules. Everything here is
plain Python, without LibreOffice.
"""

from __future__ import annotations

import json
import os
from collections import namedtuple

# One entry of the options page. *default* tells if it is used when the user has
# not chosen anything.
Rule = namedtuple("Rule", "id name category category_id default")


def base_id(rule_id):
    """MY_RULE[2] -> MY_RULE"""
    return (rule_id or "").split("[", 1)[0]


def _optional(info):
    """Whether liblanguage only uses this rule if it is asked to."""
    return info.default_off or info.picky


def group_rules(infos):
    """Turn liblanguage RuleInfo objects into one Rule for each id.

    A group is used by default if some of its rules are. The spelling rules are
    left out: LibreOffice checks the words with a spell checker.
    """
    names, categories, category_ids, defaults = {}, {}, {}, {}
    for info in infos:
        if info.is_spelling or info.unsupported:
            continue
        names.setdefault(info.id, info.name or info.id)
        categories.setdefault(info.id, info.category_name or info.category_id)
        category_ids.setdefault(info.id, info.category_id or info.category_name or "")
        defaults[info.id] = defaults.get(info.id, False) or not _optional(info)
    return [Rule(rid, names[rid], categories[rid], category_ids[rid], defaults[rid])
            for rid in names]


def _clean(value):
    """Read {language: [rule ids]}, without anything that is not that."""
    if not isinstance(value, dict):
        return {}
    return {str(language).lower(): {str(rule) for rule in rules if rule}
            for language, rules in value.items() if isinstance(rules, list) and rules}


class Settings:
    """The choices of the user. *language* is always a base code, like "en"."""

    def __init__(self, path=None, log=lambda message: None):
        self._path = path
        self._log = log
        self._ignored_everywhere = set()
        self._ignored = {}
        self._categories = {}   # the disabled ones
        self._disabled = {}
        self._enabled = {}
        self._load()

    def _load(self):
        if not self._path or not os.path.isfile(self._path):
            return
        try:
            with open(self._path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise ValueError("not a JSON object")
            everywhere = data.get("global")
            if isinstance(everywhere, list):
                self._ignored_everywhere = {str(rule) for rule in everywhere if rule}
            self._ignored = _clean(data.get("languages"))
            self._categories = _clean(data.get("disabled_categories"))
            self._disabled = _clean(data.get("disabled"))
            self._enabled = _clean(data.get("enabled"))
        except Exception as exc:
            self._log("failed to load the rules of %r: %s" % (self._path, exc))

    def _save(self):
        if not self._path:
            return

        def lists(by_language):
            return {language: sorted(rules)
                    for language, rules in sorted(by_language.items()) if rules}

        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            temporary = self._path + ".tmp"
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump({
                    "version": 1,
                    "global": sorted(self._ignored_everywhere),
                    "languages": lists(self._ignored),
                    "disabled_categories": lists(self._categories),
                    "disabled": lists(self._disabled),
                    "enabled": lists(self._enabled),
                }, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            os.replace(temporary, self._path)
        except Exception as exc:
            self._log("failed to save the rules to %r: %s" % (self._path, exc))

    # --- "Ignore rule" of Writer ------------------------------------------
    def ignore(self, rule_id, language):
        """Ignore a rule in *language*, or everywhere if it is empty."""
        rules = self._ignored.setdefault(language, set()) if language \
            else self._ignored_everywhere
        rules.update((rule_id, base_id(rule_id)))
        self._save()

    def reset_ignored(self):
        self._ignored_everywhere.clear()
        self._ignored.clear()
        self._save()

    def ignored(self, language):
        return self._ignored_everywhere | self._ignored.get(language, set())

    # --- Options page -----------------------------------------------------
    def rules(self, language, infos):
        """The rules to show, including ignored ids that are not a rule.

        The matches of some rules have an id of their own (one for each word of
        a list), and that is the id that Writer ignores. Their category is "".
        """
        rules = group_rules(infos)
        known = {rule.id for rule in rules}
        others = {base_id(rule) for rule in self.ignored(language)} - known
        return rules + [Rule(rid, rid, "", "", True) for rid in sorted(others) if rid]

    def disabled_categories(self, language):
        """The ids of the categories."""
        return set(self._categories.get(language, ()))

    def _is_expected(self, language, rule):
        """Whether the rule is used if there is no choice about it."""
        return rule.default and rule.category_id not in self._categories.get(language, ())

    def is_used(self, language, rule):
        if rule.id in self.ignored(language):
            return False
        if self._is_expected(language, rule):
            return rule.id not in self._disabled.get(language, ())
        return rule.id in self._enabled.get(language, ())

    def choose(self, language, choices, categories=()):
        """Save *choices*, pairs of (Rule, whether to use it).

        *categories* are pairs of (category id, whether it is enabled). The rules
        of a category that changes have to be in *choices*.
        """
        off = self._categories.setdefault(language, set())
        for category, used in categories:
            (off.discard if used else off.add)(category)
        disabled = self._disabled.setdefault(language, set())
        enabled = self._enabled.setdefault(language, set())
        for rule, used in choices:
            expected = self._is_expected(language, rule)
            (enabled if expected else disabled).discard(rule.id)   # says nothing
            if used == self.is_used(language, rule):
                continue
            if used:
                disabled.discard(rule.id)
                if not expected:
                    enabled.add(rule.id)
                for ignored in (self._ignored_everywhere, self._ignored.get(language, set())):
                    ignored -= {rid for rid in ignored if base_id(rid) == rule.id}
            else:
                enabled.discard(rule.id)
                if expected:
                    disabled.add(rule.id)
        self._save()

    # --- Checking ---------------------------------------------------------
    def check_options(self, language, infos):
        """Arguments of liblanguage.CheckOptions for the choices of the page.

        *infos* is a function that returns the RuleInfo objects. liblanguage
        cannot use one optional rule only: all of them are included and the
        others are excluded.
        """
        exclude = set(self._disabled.get(language, ()))
        enabled = self._enabled.get(language, ())
        categories = self._categories.get(language, ())
        optional = ()
        if enabled or categories:
            found = infos()
            rules = group_rules(found)
            exclude.update(rule.id for rule in rules
                           if rule.category_id in categories and rule.id not in enabled)
            optional = {rule.id for rule in rules if not rule.default and rule.id in enabled}
        if not optional:
            return {"exclude_rules": sorted(exclude)} if exclude else {}
        exclude.update(info.full_id for info in found
                       if _optional(info) and info.id not in optional)
        return {"exclude_rules": sorted(exclude),
                "include_disabled": True, "include_picky": True}
