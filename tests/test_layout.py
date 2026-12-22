#!/usr/bin/env python3
"""Tests of extension/ll_layout.py. They do not need LibreOffice."""

import sys
import unittest
import xml.etree.ElementTree as ElementTree
from pathlib import Path

EXTENSION = Path(__file__).resolve().parent.parent / "extension"
sys.path.insert(0, str(EXTENSION))

import ll_layout

DLG = "{http://openoffice.org/2000/dialog}"


def controls():
    """{control: (its tab or None, its place in the .xdl)}"""
    root = ElementTree.parse(EXTENSION / "dialogs" / "languages.xdl").getroot()
    return {item.get(DLG + "id"): (
        item.get(DLG + "page"),
        tuple(int(item.get(DLG + key)) for key in ("left", "top", "width", "height")))
        for item in root.find(DLG + "bulletinboard")}


class Layout(unittest.TestCase):
    def test_dialog_has_the_smallest_layout(self):
        places = {name: place for name, (_, place) in controls().items()}
        self.assertEqual(places, ll_layout.layout(ll_layout.WIDTH, ll_layout.HEIGHT))
        self.assertEqual(places, ll_layout.layout(10, 10))

    def test_controls_do_not_overlap(self):
        tabs = {name: tab for name, (tab, _) in controls().items()}
        for size in ((260, 185), (319, 303), (355, 337), (600, 200), (900, 700)):
            places = ll_layout.layout(*size)
            for name, (x, y, width, height) in places.items():
                with self.subTest(size=size, control=name):
                    self.assertTrue(x >= 0 and y >= 0 and width > 0 and height > 0)
                    self.assertTrue(x + width <= size[0] and y + height <= size[1])
                    for other, (x2, y2, width2, height2) in places.items():
                        if other == name or None not in (tabs[name], tabs[other]) \
                                and tabs[name] != tabs[other]:
                            continue
                        self.assertTrue(x + width <= x2 or x2 + width2 <= x
                                        or y + height <= y2 or y2 + height2 <= y, other)


if __name__ == "__main__":
    unittest.main()
