#!/usr/bin/env python3
"""End-to-end test of the "Rules" tab of the options page.

Run tools/build_oxt.py first. The test installs the complete package in a
temporary LibreOffice profile and drives the real page: languages, categories,
search, enabling and disabling rules, accepting and cancelling, and what is left
after restarting LibreOffice.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import unohelper
from com.sun.star.lang import Locale
from com.sun.star.linguistic2 import XLinguServiceEventListener
from com.sun.star.linguistic2.LinguServiceEventFlags import PROOFREAD_AGAIN

from run_options_test import Page, rules
from run_uno_test import DEFAULT_OXT, IMPL_NAME, check, install_extension, office

SPANISH = Locale("es", "AR", "")
GALICIAN = Locale("gl", "ES", "")
BRITISH = Locale("en", "GB", "")
CAPITALS = "LA semana pasada no vino."
CAPITALS_RULE = "MAYUSCULAS_INICIO_FRASE"
# Rules that are off by default, and a sentence for the first one.
COMMA_RULE = "DECIMAL_COMMA"
COMMA = "El precio es de 3.5 euros."
ON, OFF = "[x] ", "[ ] "


class RulesPage(Page):
    """The options page with the tab of the rules open."""

    def __init__(self, ctx):
        super().__init__(ctx)
        check(self.model("rules").StringItemList == (), "rules read before opening the tab")
        self.open_tab("rules_tab")

    def status(self):
        return self.model("rules_status").Label

    def lines(self):
        """The rules of the list, with ON or OFF for the image of their check box."""
        model = self.model("rules")
        return [{"on": ON, "off": OFF}[model.getItemImage(i).rsplit("/", 1)[1].split(".")[0]
                                       .replace("x2", "")] + text
                for i, text in enumerate(model.StringItemList)]

    def choose(self, control, text):
        items = self.model(control).StringItemList
        found = [i for i, item in enumerate(items) if item == text]
        check(len(found) == 1, "%s is not in %r" % (text, items))
        self.control(control).selectItemPos(found[0], True)
        self.call("language" if control == "language" else "filter")

    def search(self, text):
        self.model("search").Text = text
        self.call("filter")

    def select_all(self, selected=True):
        self.control("rules").selectItemsPos(
            tuple(range(len(self.lines()))), selected)
        self.call("rule")

    def only(self, rule):
        """Show and select one rule, and return its line."""
        self.choose("category", "All categories")
        self.search(rule)
        check(len(self.lines()) == 1, "search of %s: %r" % (rule, self.lines()))
        self.select_all()
        return self.lines()[0]

    def buttons(self):
        return tuple(self.model(name).Enabled for name in ("enable", "disable", "default"))

    def accept(self):
        self.call("external_event", "ok")


class Listener(unohelper.Base, XLinguServiceEventListener):
    def __init__(self):
        self.events = []

    def processLinguServiceEvent(self, event):
        self.events.append(event.nEvent)

    def disposing(self, source):
        pass


def test_page(ctx):
    check(CAPITALS_RULE in rules(ctx, CAPITALS, SPANISH), "before changing anything")
    check(COMMA_RULE not in rules(ctx, COMMA, SPANISH), "a rule that is off by default")
    proofreader = ctx.ServiceManager.createInstanceWithContext(IMPL_NAME, ctx)
    listener = Listener()
    check(proofreader.addLinguServiceEventListener(listener), "adding a listener")

    start = time.time()
    page = RulesPage(ctx)
    print("page opened in %.1f s" % (time.time() - start))
    languages = page.model("language").StringItemList
    check(len(languages) == 27 and "Catalan (ca-ES-valencia)" in languages,
          "languages: %r" % (languages,))
    page.choose("language", "Spanish")
    everything = page.lines()
    check(len(everything) > 500, "%d Spanish rules" % len(everything))
    check(page.buttons() == (False, False, False), "buttons for all the rules")
    check(page.model("enable").Label == "Enable all", "label without a selection")
    print("list OK")

    page.search("MAYUSCULAS inicio")
    check(0 < len(page.lines()) < 20, "search: %r" % page.lines())
    check(page.only(CAPITALS_RULE).startswith(ON), "a rule that is on")
    check(CAPITALS_RULE in page.status() and "enabled by default" in page.status(),
          "status: %r" % page.status())
    check(page.model("enable").Label == "Enable", "label with a selection")
    check(page.buttons() == (False, True, False), "buttons of a rule that is on")
    page.call("disable")
    check(page.lines()[0].startswith(OFF), "disabled rule")
    check(page.buttons() == (True, False, True), "buttons after disabling")
    check(page.only(COMMA_RULE).startswith(OFF), "a rule that is off")
    page.call("toggle")            # double click
    check(page.lines()[0].startswith(ON), "enabled rule")
    check(CAPITALS_RULE in rules(ctx, CAPITALS, SPANISH), "changed before accepting")
    page.search("")
    page.choose("category", "Changed rules")
    check(len(page.lines()) == 2, "changed rules: %r" % page.lines())
    check(listener.events == [], "events before accepting")
    page.accept()
    check(listener.events == [PROOFREAD_AGAIN], "events: %r" % listener.events)
    check(CAPITALS_RULE not in rules(ctx, CAPITALS, SPANISH), "disabled rule is used")
    check(COMMA_RULE in rules(ctx, COMMA, SPANISH), "enabled rule is not used")
    print("enable and disable OK")

    # Cancel: the page is closed without "ok".
    page.only(CAPITALS_RULE)
    page.call("enable")
    page.close()
    page = RulesPage(ctx)
    page.choose("language", "Spanish")
    check(page.only(CAPITALS_RULE).startswith(OFF), "cancelled change")
    check(CAPITALS_RULE not in rules(ctx, CAPITALS, SPANISH), "cancelled change is used")
    page.call("enable")
    page.call("external_event", "back")
    check(page.only(CAPITALS_RULE).startswith(OFF), "reset change")
    print("cancel OK")

    # A category, in a variant: it is for all the variants of the language.
    page.choose("language", "English (en-GB)")
    page.search("")
    page.choose("category", "Redundant Phrases")
    count = len(page.lines())
    check(count > 20 and page.buttons()[1], "category: %d rules" % count)
    page.call("disable")
    check(all(item.startswith(OFF) for item in page.lines()), "disabled category")
    check("The category is disabled" in page.status(), "status: %r" % page.status())
    check(page.buttons() == (True, False, True), "buttons of a disabled category")
    page.accept()
    page.choose("language", "English")
    page.choose("category", "Redundant Phrases")
    check(all(item.startswith(OFF) for item in page.lines()), "category of the other variant")
    check("The category is disabled" in page.status(), "category of the other variant, saved")
    # One rule of the category is an exception, then everything goes back.
    page.control("rules").selectItemPos(0, True)
    page.call("enable")
    page.accept()
    page.choose("category", "Redundant Phrases")
    check([item.startswith(ON) for item in page.lines()].count(True) == 1, "exception")
    check("The category is disabled" in page.status(), "category with an exception")
    page.choose("category", "All categories")
    page.call("default")
    page.choose("category", "Redundant Phrases")
    check("The category is disabled" not in page.status(), "default of everything")
    page.accept()
    check(any(item.startswith(ON) for item in page.lines() or [ON]), "default category")
    print("categories and variants OK")

    # "Ignore rule" of Writer is seen in the page and can be undone there.
    galician = "Eu teño un un can."
    before = rules(ctx, galician, GALICIAN)
    check(before, "no Galician error")
    proofreader.ignoreRule(before[0], GALICIAN)
    page.choose("language", "Galician")
    check(page.only(before[0]).startswith(OFF), "ignored rule in the page")
    page.call("enable")
    page.accept()
    check(rules(ctx, galician, GALICIAN) == before, "rule that is not ignored any more")
    # What Writer does when a document is checked again.
    proofreader.resetIgnoreRules()
    check(CAPITALS_RULE not in rules(ctx, CAPITALS, SPANISH), "lost when checking again")
    print("ignored rules OK")
    check(proofreader.removeLinguServiceEventListener(listener), "removing the listener")
    page.close()


def test_restart(ctx):
    check(CAPITALS_RULE not in rules(ctx, CAPITALS, SPANISH), "disabled rule after restarting")
    check(COMMA_RULE in rules(ctx, COMMA, SPANISH), "enabled rule after restarting")
    page = RulesPage(ctx)
    page.choose("language", "Spanish")
    page.choose("category", "Changed rules")
    check(len(page.lines()) == 2, "changed rules: %r" % page.lines())
    page.call("default")
    page.accept()
    page.close()
    check(CAPITALS_RULE in rules(ctx, CAPITALS, SPANISH), "default rule is not used")
    check(COMMA_RULE not in rules(ctx, COMMA, SPANISH), "default rule is used")
    print("restart and defaults OK")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--oxt", type=Path, default=DEFAULT_OXT)
    args = parser.parse_args(argv)
    os.environ["LC_ALL"] = "C.UTF-8"   # the page in English
    profile = Path(tempfile.mkdtemp(prefix="lllo-rules-"))
    try:
        install_extension(args.oxt.resolve(), profile)
        with office(profile) as ctx:
            test_page(ctx)
        with office(profile) as ctx:
            test_restart(ctx)
        print("ALL TESTS PASSED")
        return 0
    finally:
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
