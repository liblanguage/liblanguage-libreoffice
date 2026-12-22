#!/usr/bin/env python3
"""End-to-end test of the options page and of the package without languages.

Run tools/build_oxt.py and tools/build_oxt.py --lite first. The test installs
the lite package in a temporary LibreOffice profile, with a catalog that points
to a local web server; the language packs come from the complete package. It
drives the real options page: install, damaged file, cancel, remove, and what
is left after restarting LibreOffice and after updating the extension.

With --published it uses the package as it is and downloads the smallest
language from GitHub.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import uno
from com.sun.star.awt import Rectangle, WindowDescriptor
from com.sun.star.awt.WindowClass import TOP
from com.sun.star.lang import Locale

from run_uno_test import (
    DEFAULT_OXT, IMPL_NAME, IMPL_NAME_SPELL, ROOT, SERVICE_NAME, SERVICE_NAME_SPELL,
    check, install_extension, office, prop, utf16_len)

LITE_OXT = ROOT / "dist" / "liblanguage-libreoffice-lite.oxt"
EXTENSION_ID = "org.liblanguage.libreoffice"
IMPL_NAME_OPTIONS = "org.liblanguage.LibreOfficeOptions"
SPANISH = Locale("es", "ES", "")
GALICIAN = Locale("gl", "ES", "")
VALENCIAN = Locale("qlt", "ES", "ca-ES-valencia")


class Server(ThreadingHTTPServer):
    """Serves the packs; "de" arrives damaged and "ca" never ends."""

    daemon_threads = True

    def __init__(self, packs):
        self.packs = packs
        self.requests = []
        self.stopped = threading.Event()
        super().__init__(("127.0.0.1", 0), Handler)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        code = self.path.rsplit("/", 1)[-1].split(".")[0]
        self.server.requests.append(code)
        body = self.server.packs[code]
        if code == "de":
            body = body[:-1] + bytes([body[-1] ^ 1])
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            if code == "ca":
                self.wfile.write(body[:len(body) // 2])
                self.wfile.flush()
                self.server.stopped.wait(60)
            else:
                self.wfile.write(body)
        except ConnectionError:   # cancelled
            pass

    def log_message(self, *args):
        pass


def with_catalog(oxt, catalog, out):
    """Copy *oxt* with another languages.json."""
    with zipfile.ZipFile(oxt) as source, zipfile.ZipFile(out, "w") as target:
        for item in source.infolist():
            data = source.read(item)
            if item.filename == "languages.json":
                data = json.dumps(catalog).encode()
            target.writestr(item, data)


class Page:
    """The options page, opened like Tools > Options does."""

    def __init__(self, ctx):
        smgr = ctx.ServiceManager
        toolkit = smgr.createInstanceWithContext("com.sun.star.awt.Toolkit", ctx)
        descriptor = WindowDescriptor()
        descriptor.Type = TOP
        descriptor.WindowServiceName = "window"
        descriptor.Bounds = Rectangle(0, 0, 600, 400)
        self.parent = toolkit.createWindow(descriptor)
        location = ctx.getValueByName(
            "/singletons/com.sun.star.deployment.PackageInformationProvider"
        ).getPackageLocation(EXTENSION_ID)
        self.handler = smgr.createInstanceWithContext(IMPL_NAME_OPTIONS, ctx)
        self.window = smgr.createInstanceWithContext(
            "com.sun.star.awt.ContainerWindowProvider", ctx).createContainerWindow(
                location + "/dialogs/languages.xdl", "", self.parent, self.handler)
        self.call("external_event", "initialize")

    def call(self, method, event=None):
        check(self.handler.callHandlerMethod(self.window, event, method), method)

    def control(self, name):
        return self.window.getControl(name)

    def open_tab(self, name):
        self.call(name)
        step = self.window.getModel().Step
        check((step, self.model("languages_tab").State, self.model("rules_tab").State)
              == {"languages_tab": (1, 1, 0), "rules_tab": (2, 0, 1)}[name], name)

    def model(self, name):
        return self.control(name).getModel()

    def items(self):
        return list(self.model("list").StringItemList)

    def item(self, name):
        found = [item for item in self.items() if item.startswith(name + " (")]
        check(len(found) == 1, "%s is not in %r" % (name, self.items()))
        return found[0]

    def select(self, *names):
        control = self.control("list")
        control.selectItemsPos(tuple(range(len(self.items()))), False)
        control.selectItemsPos(
            tuple(self.items().index(self.item(name)) for name in names), True)
        self.call("select")

    def enabled(self):
        return self.model("install").Enabled, self.model("remove").Enabled

    def status(self):
        return self.model("status").Label

    def wait(self, text, timeout=60):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.status().startswith(text):
                return
            time.sleep(0.05)
        raise AssertionError("status is %r, not %r" % (self.status(), text))

    def close(self):
        self.window.dispose()
        self.parent.dispose()


def configured(ctx, locale):
    manager = ctx.ServiceManager.createInstanceWithContext(
        "com.sun.star.linguistic2.LinguServiceManager", ctx)
    return tuple(
        list(manager.getConfiguredServices(service, locale)).count(name)
        for service, name in ((SERVICE_NAME, IMPL_NAME), (SERVICE_NAME_SPELL, IMPL_NAME_SPELL)))


def rules(ctx, text, locale):
    proofreader = ctx.ServiceManager.createInstanceWithContext(IMPL_NAME, ctx)
    return [error.aRuleIdentifier for error in proofreader.doProofreading(
        "doc", text, locale, 0, utf16_len(text), ()).aErrors]


def check_spanish(ctx):
    check("MAYUSCULAS_INICIO_FRASE" in rules(ctx, "LA semana pasada no vino.", SPANISH),
          "Spanish is not checked")
    speller = ctx.ServiceManager.createInstanceWithContext(IMPL_NAME_SPELL, ctx)
    check(speller.hasLocale(SPANISH) and not speller.isValid("semanna", SPANISH, ()),
          "Spanish words are not checked")
    check(configured(ctx, SPANISH) == (1, 1), "es-ES: %r" % (configured(ctx, SPANISH),))
    manager = ctx.ServiceManager.createInstanceWithContext(
        "com.sun.star.linguistic2.LinguServiceManager", ctx)
    for service, name in ((SERVICE_NAME, IMPL_NAME), (SERVICE_NAME_SPELL, IMPL_NAME_SPELL)):
        check(name in manager.getAvailableServices(service, SPANISH),
              "Writing Aids does not know %s" % name)
    iterator = ctx.ServiceManager.createInstanceWithContext(
        "com.sun.star.linguistic2.ProofreadingIterator", ctx)
    desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
    document = desktop.loadComponentFromURL(
        "private:factory/swriter", "_blank", 0, (prop("Hidden", True),))
    try:
        sample = "LA semana pasada no vino."
        text = document.getText()
        text.setString(sample)
        cursor = text.createTextCursor()
        cursor.gotoEnd(True)
        cursor.CharLocale = SPANISH
        paragraph = document.getFlatParagraphIterator(2, True).getFirstPara()
        found = iterator.checkSentenceAtPosition(
            document, paragraph, sample, SPANISH, 0, len(sample), 0)
        check(any(e.aRuleIdentifier == "MAYUSCULAS_INICIO_FRASE" for e in found.aErrors),
              "Writer does not check Spanish")
    finally:
        document.close(True)


def test_local(lite, full, work):
    codes = ("br", "ca", "de", "es", "gl")
    with zipfile.ZipFile(full) as archive:
        packs = {code: archive.read("data/%s/language.llpack" % code) for code in codes}
    server = Server(packs)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    catalog = {
        "release": "test", "url": "http://127.0.0.1:%d/" % server.server_port,
        "languages": {code: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                      for code, data in packs.items()}}
    oxt = work / "test.oxt"
    with_catalog(lite, catalog, oxt)
    profile = work / "profile"
    profile.mkdir()
    packs_dir = profile / "user" / "liblanguage"
    install_extension(oxt, profile)

    with office(profile) as ctx:
        proofreader = ctx.ServiceManager.createInstanceWithContext(IMPL_NAME, ctx)
        check(proofreader.getLocales() == (), "languages without data are offered")
        check(configured(ctx, SPANISH) == (0, 0), "configured without data")
        page = Page(ctx)
        check(len(page.items()) == 5 and all("not installed" in i for i in page.items()),
              "initial list: %r" % page.items())
        check(page.enabled() == (False, False), "buttons without a selection")
        check(server.requests == [], "downloaded without being asked")
        page.open_tab("rules_tab")
        check(page.model("rules_status").Label.startswith("Install a language"),
              "rules without languages")
        page.open_tab("languages_tab")
        print("package without languages OK")

        page.select("Spanish", "Galician")
        check(page.enabled() == (True, False), "buttons with languages to install")
        page.call("install")
        page.wait("Installed: Galician, Spanish.")
        check(server.requests == ["gl", "es"], "requests: %r" % server.requests)
        check("(installed)" in page.item("Spanish"), "list after installing")
        page.open_tab("rules_tab")
        check(page.model("language").StringItemList == ("Galician", "Spanish"),
              "languages with rules after installing")
        page.open_tab("languages_tab")
        check(page.enabled() == (False, True), "buttons with installed languages")
        check_spanish(ctx)
        check(configured(ctx, GALICIAN) == (1, 0), "gl-ES: %r" % (configured(ctx, GALICIAN),))
        check(len(proofreader.getLocales()) == 24, "locales after installing")
        print("install OK, used without restarting")

        page.select("German")
        page.call("install")
        page.wait("The file of German was damaged")
        check("(not installed)" in page.item("German"), "damaged pack in the list")
        check(not (packs_dir / "de").exists(), "a damaged pack was left")
        print("damaged file OK")

        page.select("Catalan")
        page.call("install")
        page.wait("Downloading Catalan")
        check(page.model("install").Label == "Cancel", "no cancel button")
        page.close()               # the download goes on
        page = Page(ctx)
        page.wait("Downloading Catalan")
        page.call("install")
        server.stopped.set()
        page.wait("Download cancelled.")
        check(not (packs_dir / "ca").exists(), "a partial pack was left")
        check(configured(ctx, VALENCIAN) == (0, 0), "cancelled language configured")
        print("cancel and closing the page OK")

        page.select("Breton")
        page.call("install")
        page.wait("Installed: Breton.")
        page.select("Galician")
        page.call("remove")
        page.wait("Removed: Galician.")
        check(not (packs_dir / "gl").exists(), "the pack was not removed")
        check(configured(ctx, GALICIAN) == (0, 0), "removed language configured")
        check(not proofreader.hasLocale(GALICIAN), "removed language offered")
        check_spanish(ctx)
        print("remove OK")
        page.close()

    # A pack that cannot be loaded, and an update of the extension.
    (packs_dir / "br" / "language.llpack").write_bytes(b"not a language pack")
    install_extension_again(oxt, profile)
    with office(profile) as ctx:
        check_spanish(ctx)
        check(configured(ctx, GALICIAN) == (0, 0), "removed language is back")
        proofreader = ctx.ServiceManager.createInstanceWithContext(IMPL_NAME, ctx)
        breton = Locale("br", "FR", "")
        check(proofreader.hasLocale(breton), "Breton before using it")
        check(rules(ctx, "Me a zo o vont da France.", breton) == [], "broken pack")
        check(not proofreader.hasLocale(breton), "a broken language is still offered")
        page = Page(ctx)
        check("(update available)" in page.item("Breton"), "broken pack in the list")
        page.select("Breton")
        check(page.enabled() == (True, True), "buttons with a broken pack")
        page.call("install")
        page.wait("Installed: Breton.")
        check(rules(ctx, "Me a zo o vont da France.", breton) == ["BR_TOPO"], "repaired pack")
        page.close()
        print("restart, extension update and broken pack OK")
    server.shutdown()


def install_extension_again(oxt, profile):
    subprocess.run(["unopkg", "-env:UserInstallation=file://" + str(profile),
                    "add", "--force", str(oxt)], check=True)


def test_included(full, work):
    """The complete package: everything is included, nothing can be removed."""
    profile = work / "profile-full"
    profile.mkdir()
    install_extension(full, profile)
    with office(profile) as ctx:
        page = Page(ctx)
        check(len(page.items()) == 13 and all("(included)" in i for i in page.items()),
              "list of the complete package: %r" % page.items())
        page.select("Spanish")
        check(page.enabled() == (False, False), "buttons with an included language")
        page.close()
    print("complete package OK")


def test_broken_library(full, work):
    """Nothing is offered if the native library cannot be loaded."""
    oxt = work / "broken.oxt"
    with zipfile.ZipFile(full) as source, zipfile.ZipFile(oxt, "w") as target:
        for item in source.infolist():
            if item.filename.startswith("data/") and "/es/" not in item.filename:
                continue
            broken = item.filename == "liblanguage_native.so"
            target.writestr(item, b"not a library" if broken else source.read(item))
    profile = work / "profile-broken"
    profile.mkdir()
    install_extension(oxt, profile)
    with office(profile) as ctx:
        for name in (IMPL_NAME, IMPL_NAME_SPELL):
            service = ctx.ServiceManager.createInstanceWithContext(name, ctx)
            check(service.getLocales() == () and not service.hasLocale(SPANISH),
                  "%s offers languages without a library" % name)
        check(configured(ctx, SPANISH) == (0, 0), "configured without a library")
        page = Page(ctx)
        check(page.status().startswith("The checker does not work on this computer"),
              "status without a library: %r" % page.status())
        page.close()
    print("broken library OK")


def test_published(lite, work):
    profile = work / "profile"
    profile.mkdir()
    install_extension(lite, profile)
    with office(profile) as ctx:
        page = Page(ctx)
        check(len(page.items()) == 13, "languages: %r" % page.items())
        page.select("Asturian")
        page.call("install")
        page.wait("Installed: Asturian.", timeout=120)
        asturian = Locale("ast", "ES", "")
        speller = ctx.ServiceManager.createInstanceWithContext(IMPL_NAME_SPELL, ctx)
        check(speller.isValid("pallabra", asturian, ())
              and not speller.isValid("pallabrra", asturian, ()), "Asturian words")
        page.close()
    print("download from GitHub OK")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--oxt", type=Path, default=DEFAULT_OXT)
    parser.add_argument("--lite-oxt", type=Path, default=LITE_OXT)
    parser.add_argument("--published", action="store_true")
    args = parser.parse_args(argv)
    os.environ["LC_ALL"] = "C.UTF-8"   # the page in English
    work = Path(tempfile.mkdtemp(prefix="lllo-options-"))
    try:
        if args.published:
            test_published(args.lite_oxt.resolve(), work)
        else:
            test_local(args.lite_oxt.resolve(), args.oxt.resolve(), work)
            test_included(args.oxt.resolve(), work)
            test_broken_library(args.oxt.resolve(), work)
        print("ALL TESTS PASSED")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
