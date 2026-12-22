# -*- coding: utf-8 -*-
"""Where the controls of the options page go (dialogs/languages.xdl).

LibreOffice gives the page all the space of the options dialog, which the user
can resize. The unit is the one of dialogs (com.sun.star.util.MeasureUnit.APPFONT),
which follows the size of the text. No LibreOffice here.
"""

WIDTH, HEIGHT = 260, 185   # the smallest page; the positions of the .xdl

_MARGIN = 6
_GAP = 4
_BUTTON = 15
_LABEL = 9
_STATUS = 19     # two lines
_WIDE = 64       # a button


def layout(width, height):
    """Return {control: (x, y, width, height)} for a page of that size."""
    width, height = max(width, WIDTH), max(height, HEIGHT)
    right, bottom = width - _MARGIN, height - _MARGIN
    inner = right - _MARGIN
    places = {
        "languages_tab": (_MARGIN, 4, _WIDE, _BUTTON),
        "rules_tab": (_MARGIN + _WIDE + 2, 4, _WIDE, _BUTTON),
        "tabs_line": (_MARGIN, 20, inner, 3),
    }
    top = 27
    status = bottom - _STATUS
    buttons = status - _GAP - _BUTTON

    # Languages: text, list, buttons and the progress of the download.
    intro = 10 if inner >= 340 else 20   # one line or two
    listed = top + intro + _GAP
    places["intro"] = (_MARGIN, top, inner, intro)
    places["list"] = (_MARGIN, listed, inner, buttons - _GAP - listed)
    places["install"] = (_MARGIN, buttons, _WIDE, _BUTTON)
    places["remove"] = (_MARGIN + _WIDE + _GAP, buttons, _WIDE, _BUTTON)
    progress = _MARGIN + 2 * (_WIDE + _GAP) + _GAP
    places["progress"] = (progress, buttons + 4, right - progress, 7)
    places["status"] = (_MARGIN, status, inner, _STATUS)

    # Rules: what to list in the left column, the list in the other.
    column = min(max(width * 3 // 10, 76), 120)
    first = top + _LABEL + 1
    space = buttons + _BUTTON - first - _GAP - _LABEL - 1   # of the two lists
    language = min(space * 2 // 5, 120)
    category = first + language + _GAP
    places["language_label"] = (_MARGIN, top, column, _LABEL)
    places["language"] = (_MARGIN, first, column, language)
    places["category_label"] = (_MARGIN, category, column, _LABEL)
    places["category"] = (_MARGIN, category + _LABEL + 1, column, space - language)
    left = _MARGIN + column + _MARGIN
    places["search_label"] = (left, top, right - left, _LABEL)
    places["search"] = (left, first, right - left, 14)
    rules = first + 14 + _GAP
    places["rules"] = (left, rules, right - left, buttons - _GAP - rules)
    button = min((right - left - 2 * 3) // 3, _WIDE)
    for i, name in enumerate(("enable", "disable", "default")):
        places[name] = (left + i * (button + 3), buttons, button, _BUTTON)
    places["rules_status"] = (_MARGIN, status, inner, _STATUS)
    return places
