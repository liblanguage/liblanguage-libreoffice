# -*- coding: utf-8 -*-
"""The "Rules" tab of the options page (ll_options.py).

Nothing changes until the user accepts the dialog.
The language and the category are plain lists, not drop-down ones: inside the
options dialog LibreOffice (26.2, gtk3) opens the list of those far from its control.
"""

from __future__ import annotations

import os
import traceback
import unicodedata

import uno
from com.sun.star.awt import Size
from com.sun.star.lang import EventObject
from com.sun.star.util.MeasureUnit import APPFONT

_TEXTS = {
    "en": {
        "language_label": "Language:", "category_label": "Category:",
        "search_label": "Search:",
        "all": "All categories", "changed": "Changed rules",
        "other": "Ignored in Writer",
        "enable": "Enable", "disable": "Disable", "default": "Default",
        "enable_all": "Enable all", "disable_all": "Disable all",
        "default_all": "Default for all",
        "count": "%d rules, %d enabled. Double-click a rule to enable or disable it.",
        "category_off": "%d rules, %d enabled. The category is disabled: the rules "
                        "that a new version adds to it will be too.",
        "selected": "%d rules selected.",
        "on": "enabled by default", "off": "disabled by default",
        "now_on": "enabled (disabled by default)",
        "now_off": "disabled (enabled by default)",
        "none": "Install a language in the other tab to see its rules.",
        "error": "The rules of this language could not be loaded.",
    },
    "es": {
        "language_label": "Idioma:", "category_label": "Categoría:",
        "search_label": "Buscar:",
        "all": "Todas las categorías", "changed": "Reglas cambiadas",
        "other": "Ignoradas en Writer",
        "enable": "Activar", "disable": "Desactivar", "default": "Predeterminado",
        "enable_all": "Activar todas", "disable_all": "Desactivar todas",
        "default_all": "Predeterminar todas",
        "count": "%d reglas, %d activadas. Haga doble clic en una regla para "
                 "activarla o desactivarla.",
        "category_off": "%d reglas, %d activadas. La categoría está desactivada: "
                        "también lo estarán las reglas que agregue una versión nueva.",
        "selected": "%d reglas seleccionadas.",
        "on": "activada de forma predeterminada",
        "off": "desactivada de forma predeterminada",
        "now_on": "activada (de forma predeterminada, desactivada)",
        "now_off": "desactivada (de forma predeterminada, activada)",
        "none": "Instale un idioma en la otra pestaña para ver sus reglas.",
        "error": "No se pudieron cargar las reglas de este idioma.",
    },
}
_IMAGES = uno.systemPathToFileUrl(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "images"))


def _fold(text):
    """Lower case without accents, to search and sort."""
    return "".join(char for char in unicodedata.normalize("NFD", text.casefold())
                   if not unicodedata.combining(char))


def _title(text):
    text = text.strip()
    return text[:1].upper() + text[1:]


def _order(rule):
    """Sort by name, without the marks before it (*alrededor)."""
    name = _fold(rule.name)
    start = next((i for i, char in enumerate(name) if char.isalnum()), 0)
    return name[start:], rule.id


class RulesView:
    """The controls of the tab and the choices that are not saved yet.

    *control* is a function that finds a control and *name* gives the name of a
    language. *checker* gives the rules and saves the choices:
      languages()                 engine codes, like "es" or "en-GB"
      preferred()                 the engine code to show first, or None
      rules(code)                 [(Rule, whether it is used)]
      disabled_categories(language)          category ids
      choose(language, choices, categories)  saves {rule id: whether to use it} and
                                             {category id: whether it is enabled}
    """

    def __init__(self, checker, control, texts, name, log):
        self.checker = checker
        self.control = control
        self.texts = _TEXTS[texts]
        self.name = name
        self.log = log
        self.codes = None      # languages of the control, None if never shown
        self.code = None
        self.pending = {}      # base language -> {rule id: whether to use it}
        self.pending_categories = {}   # base language -> {category id: enabled}
        self.off = set()       # ids of the disabled categories, saved
        self.rules = ()        # of the language
        self.used = {}         # rule id -> saved choice
        self.categories = ()   # names, in the order of the control after two others
        self.shown = ()        # the rules of the list
        self.scale = None
        for label in ("language_label", "category_label", "search_label"):
            self.model(label).Label = self.texts[label]

    def model(self, name):
        return self.control(name).getModel()

    def position(self, name):
        return self.control(name).getSelectedItemPos()

    def fill(self, name, items, position):
        self.model(name).StringItemList = tuple(items)
        if items:
            self.control(name).selectItemPos(position, True)
            self.control(name).makeVisible(max(position - 1, 0))

    def language_name(self, code):
        base, _, region = code.partition("-")
        return "%s (%s)" % (self.name(base), code) if region else self.name(base)

    # --- What is shown ----------------------------------------------------
    def show(self):
        """Called when the tab is opened: the languages can be others."""
        codes = tuple(sorted(self.checker.languages(), key=self.language_name))
        if codes == self.codes:
            return
        self.codes = codes
        code = self.code if self.code in codes else self.checker.preferred()
        if code not in codes:
            code = codes[0] if codes else None
        self.fill("language", [self.language_name(item) for item in codes],
                  codes.index(code) if code else 0)
        self.model("language").Enabled = bool(codes)
        self.show_language(code)

    def show_language(self, code):
        self.code = code
        error = "" if code else self.texts["none"]
        found = ()
        self.off = set()
        if code:
            try:
                found = self.checker.rules(code)
                self.off = self.checker.disabled_categories(self.language())
            except Exception:
                self.log("rules of %r:\n%s" % (code, traceback.format_exc()))
                error = self.texts["error"]
        self.rules = tuple(sorted((rule for rule, _ in found), key=_order))
        self.used = {rule.id: used for rule, used in found}
        self.categories = tuple(sorted({self.category(rule) for rule in self.rules}, key=_fold))
        self.fill("category",
                  (self.texts["all"], self.texts["changed"]) + self.categories, 0)
        for name in ("category", "search", "rules"):
            self.model(name).Enabled = bool(self.rules)
        self.show_rules()
        if error:
            self.model("rules_status").Label = error

    def category(self, rule):
        return _title(rule.category) or self.texts["other"]

    def language(self):
        return self.code.split("-", 1)[0]

    def choices(self):
        return self.pending.setdefault(self.language(), {}) if self.code else {}

    def category_choices(self):
        return self.pending_categories.setdefault(self.language(), {}) if self.code else {}

    def is_used(self, rule):
        choices = self.choices()
        if rule.id in choices:
            return choices[rule.id]
        enabled = self.category_choices().get(rule.category_id)
        # A rule that the variant where the category was changed does not have.
        return self.used[rule.id] if enabled is None else enabled and rule.default

    def disabled_categories(self):
        choices = self.category_choices()
        return {category for category in self.off | set(choices)
                if not choices.get(category, False)}

    def whole_categories(self):
        """The ids of the category of the list, if all of it is shown."""
        position = self.position("category")
        if position < 2 or self.model("search").Text.strip():
            return set()
        name = self.categories[position - 2]
        return {rule.category_id for rule in self.rules
                if rule.category_id and self.category(rule) == name}

    def image(self, rule):
        """The check box of a rule; LibreOffice does not scale the images."""
        if self.scale is None:
            height = self.control("rules").convertSizeToPixel(Size(100, 100), APPFONT).Height
            self.scale = "x2" if height >= 330 else ""
        return "%s/%s%s.png" % (_IMAGES, "on" if self.is_used(rule) else "off", self.scale)

    def filtered(self):
        """Whether a category or a search limits the list."""
        return self.position("category") > 0 or bool(self.model("search").Text.strip())

    def show_rules(self):
        """Fill the list again, for another category or search."""
        words = _fold(self.model("search").Text).split()
        position = self.position("category")
        shown = self.rules
        if position == 1:
            shown = [rule for rule in shown if self.is_used(rule) != rule.default]
        elif position > 1:
            name = self.categories[position - 2]
            shown = [rule for rule in shown if self.category(rule) == name]
        if words:
            shown = [rule for rule in shown
                     if all(word in _fold(rule.name + " " + rule.id) for word in words)]
        self.shown = tuple(shown)
        self.fill_rules()
        self.show_state()

    def fill_rules(self):
        """Put the rules in the list, all at once.

        The list is rebuilt for each image that changes in the model (3000 rules
        took 2.5 seconds), so the control does not listen to it in the meantime.
        """
        control, model = self.control("rules"), self.model("rules")
        model.removeItemListListener(control)
        try:
            model.StringItemList = tuple(_title(rule.name) for rule in self.shown)
            for i, rule in enumerate(self.shown):
                model.setItemImage(i, self.image(rule))
        finally:
            model.addItemListListener(control)
            control.itemListChanged(EventObject(model))

    def selected(self):
        return [self.shown[i] for i in self.control("rules").getSelectedItemsPos()
                if i < len(self.shown)]

    def show_state(self):
        """The buttons and the text under the list."""
        selected = self.selected()
        for name in ("enable", "disable", "default"):
            self.model(name).Label = self.texts[name if selected else name + "_all"]
        targets = selected or self.shown
        # Without a selection the buttons are for the whole list; it is too easy
        # to change all the rules of a language that way.
        allowed = bool(selected) or self.filtered()
        categories = set() if selected else self.whole_categories()
        off = categories & self.disabled_categories()
        self.model("enable").Enabled = bool(off) or allowed and any(
            not self.is_used(rule) for rule in targets)
        self.model("disable").Enabled = categories != off or allowed and any(
            self.is_used(rule) for rule in targets)
        self.model("default").Enabled = bool(off) or any(
            self.is_used(rule) != rule.default for rule in targets)
        if len(selected) == 1:
            rule = selected[0]
            used = self.is_used(rule)
            state = ("on" if used else "off") if used == rule.default else (
                "now_on" if used else "now_off")
            status = "%s\n%s \u2013 %s \u2013 %s" % (
                _title(rule.name), self.category(rule), rule.id,
                self.texts[state])
        elif selected:
            status = self.texts["selected"] % len(selected)
        else:
            whole_off = bool(categories) and categories == off
            status = self.texts["category_off" if whole_off else "count"] % (
                len(self.shown), sum(self.is_used(rule) for rule in self.shown))
        self.model("rules_status").Label = status

    # --- What the user does -----------------------------------------------
    def change(self, wanted, categories=None):
        """Set the selected rules, or all of the list, to wanted(rule).

        Without a selection a whole category is also enabled or disabled
        (*categories*), which decides about the rules that it does not have yet.
        """
        positions = self.control("rules").getSelectedItemsPos()
        choices = self.choices()
        selected = self.selected()
        if not selected and categories is not None:
            whole = self.whole_categories()
            if categories and self.position("category") < 2 \
                    and not self.model("search").Text.strip():
                whole = self.disabled_categories()   # everything is shown
            self.category_choices().update(dict.fromkeys(whole, categories))
        for rule in selected or self.shown:
            choices[rule.id] = wanted(rule)
        # The rules stay in the list of changed rules, to be able to go back.
        model = self.model("rules")
        images = [self.image(rule) for rule in self.shown]
        changed = [i for i, image in enumerate(images) if image != model.getItemImage(i)]
        if len(changed) > 50:
            self.fill_rules()
        else:   # does not move the list
            for i in changed:
                model.setItemImage(i, images[i])
        if positions:
            self.control("rules").selectItemsPos(positions, True)
        self.show_state()

    def save(self):
        for language, choices in self.pending.items():
            categories = self.pending_categories.get(language, {})
            if choices or categories:
                self.checker.choose(language, choices, categories)
        self.reload()

    def reload(self):
        """Forget what was not saved."""
        self.pending.clear()
        self.pending_categories.clear()
        self.show_language(self.code)

    def handle(self, method):
        if method == "language":
            position = self.position("language")
            if 0 <= position < len(self.codes) and self.codes[position] != self.code:
                self.show_language(self.codes[position])
        elif method == "filter":
            self.show_rules()
        elif method == "rule":
            self.show_state()
        elif method == "toggle":
            if self.selected():
                self.change(lambda rule: not self.is_used(rule))
        elif method == "enable":
            self.change(lambda rule: True, True)
        elif method == "disable":
            self.change(lambda rule: False, False)
        elif method == "default":
            self.change(lambda rule: rule.default, True)
        elif method == "ok":
            self.save()
        elif method == "back":
            self.reload()
