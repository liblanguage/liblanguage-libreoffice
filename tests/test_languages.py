#!/usr/bin/env python3
"""Tests of extension/ll_languages.py (no LibreOffice needed)."""

import hashlib
import json
import re
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "extension"))

import ll_languages as ll  # noqa: E402

GOOD = bytes(range(256)) * 1000
NEW = GOOD[::-1]
FILES = {"es": GOOD, "de": GOOD, "fr": GOOD, "it": GOOD, "gl": GOOD, "pt": GOOD}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path.rsplit("/", 1)[-1]
        if name == "gl.llpack":          # not there
            return self.send_error(404)
        if name == "pt.llpack":          # sent to a plain HTTP address
            self.send_response(302)
            self.send_header("Location", "http://example.invalid/pt.llpack")
            return self.end_headers()
        body = GOOD
        if name == "de.llpack":          # same size, other content
            body = GOOD[:-1] + b"x"
        elif name == "it.llpack":        # too long
            body = GOOD + b"x"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body[:1000] if name == "fr.llpack" else body)  # cut

    def log_message(self, *args):
        pass


class StoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.user = self.root / "user"
        (self.root / "included" / "en").mkdir(parents=True)
        (self.root / "included" / "en" / ll.PACK_NAME).write_bytes(b"x")
        self.catalog = {
            "release": "v0", "url": "http://127.0.0.1:%d/v0/" % self.server.server_port,
            "languages": {code: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                          for code, data in FILES.items()}}
        self.store = ll.Store(str(self.root / "included"), str(self.user), self.catalog)

    def files(self):
        return sorted(str(path.relative_to(self.user)) for path in self.user.rglob("*"))

    def fails(self, code, reason):
        with self.assertRaises(ll.DownloadError) as caught:
            self.store.download(code, proxies={})
        self.assertEqual(caught.exception.reason, reason)

    def test_install_and_remove(self):
        self.assertEqual(self.store.codes(), ("en",))
        self.assertEqual(self.store.state("es"), ll.MISSING)
        seen = []
        self.store.download("es", seen.append, proxies={})
        self.assertEqual(seen[-1], len(GOOD))
        self.assertEqual(self.store.state("es"), ll.INSTALLED)
        self.assertEqual(self.store.codes(), ("en", "es"))
        self.assertEqual(self.store.data_dir("es"), str(self.user / "es"))
        self.assertEqual(self.files(), ["es", "es/" + ll.PACK_NAME])
        self.store.remove("es")
        self.assertEqual(self.store.state("es"), ll.MISSING)
        self.assertEqual(self.files(), [])

    def test_included(self):
        self.assertEqual(self.store.state("en"), ll.INCLUDED)
        self.store.remove("en")
        self.assertEqual(self.store.state("en"), ll.INCLUDED)

    def test_failures_leave_nothing(self):
        for code, reason in (("de", "damaged"), ("it", "damaged"), ("fr", "network"),
                             ("gl", "network"), ("pt", "network")):
            with self.subTest(code):
                self.fails(code, reason)
                self.assertEqual(self.files(), [])
        self.catalog["url"] = "http://127.0.0.1:1/"
        self.fails("es", "network")
        self.catalog["url"] = "http://example.invalid/"
        self.fails("es", "network")
        self.assertEqual(self.files(), [])

    def test_failure_keeps_the_old_pack(self):
        pack = self.user / "de" / ll.PACK_NAME
        pack.parent.mkdir(parents=True)
        pack.write_bytes(NEW)
        self.assertEqual(self.store.state("de"), ll.OUTDATED)
        self.fails("de", "damaged")
        self.assertEqual(pack.read_bytes(), NEW)
        self.assertEqual(self.files(), ["de", "de/" + ll.PACK_NAME])

    def test_update(self):
        pack = self.user / "es" / ll.PACK_NAME
        pack.parent.mkdir(parents=True)
        pack.write_bytes(NEW)
        self.store.download("es", proxies={})
        self.assertEqual(self.store.state("es"), ll.INSTALLED)

    def test_cancel(self):
        with self.assertRaises(ll.Cancelled):
            self.store.download("es", cancelled=lambda: True, proxies={})
        self.assertEqual(self.files(), [])
        self.catalog["url"] = "http://127.0.0.1:1/"
        with self.assertRaises(ll.Cancelled):   # and the connection fails too
            self.store.download("es", cancelled=lambda: True, proxies={})
        self.assertEqual(self.files(), [])

    def test_cannot_write(self):
        self.user.write_text("a file, not a directory")
        self.fails("es", "write")
        self.store.user_root = None
        self.fails("es", "write")


class CatalogTest(unittest.TestCase):
    def test_published_catalog(self):
        catalog = ll.load_catalog(str(ROOT / "extension" / "languages.json"))
        self.assertEqual(len(catalog["languages"]), 13)
        self.assertTrue(catalog["url"].startswith("https://github.com/liblanguage/"))
        self.assertTrue(catalog["url"].endswith("/%s/" % catalog["release"]))

    def test_workflows_pin_the_same_release(self):
        release = json.loads((ROOT / "extension" / "languages.json").read_text())["release"]
        for path in (ROOT / ".github" / "workflows").glob("*.yml"):
            pinned = re.search(r"LL_LIBLANGUAGE_REF: (\S+)", path.read_text()).group(1)
            self.assertEqual(pinned, release, path.name)


if __name__ == "__main__":
    unittest.main()
