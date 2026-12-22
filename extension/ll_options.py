# -*- coding: utf-8 -*-
"""Options page to download and remove languages and to choose the rules.

Tools > Options > Language Settings > Offline Grammar Checker. The page is
dialogs/languages.xdl and LibreOffice sends its events to LlOptionsHandler.
It has two tabs; the one of the rules is in ll_rules_page.py.
Downloads run in a thread that goes on if the dialog is closed; everything that
touches LibreOffice runs in its main thread, through com.sun.star.awt.AsyncCallback.
"""

from __future__ import annotations

import threading
import time
import traceback

import unohelper

from com.sun.star.awt import Size, XCallback, XContainerWindowEventHandler, XWindowListener
from com.sun.star.beans import PropertyValue
from com.sun.star.lang import XServiceInfo
from com.sun.star.util.MeasureUnit import APPFONT

import ll_languages
import ll_layout
import ll_rules_page

IMPL_NAME_OPTIONS = "org.liblanguage.LibreOfficeOptions"

_NAMES = {
    "en": {
        "ast": "Asturian", "br": "Breton", "ca": "Catalan", "da": "Danish",
        "de": "German", "en": "English", "es": "Spanish", "fr": "French",
        "gl": "Galician", "it": "Italian", "pt": "Portuguese", "ro": "Romanian",
        "sk": "Slovak",
    },
    "es": {
        "ast": "Asturiano", "br": "Bretón", "ca": "Catalán", "da": "Danés",
        "de": "Alemán", "en": "Inglés", "es": "Español", "fr": "Francés",
        "gl": "Gallego", "it": "Italiano", "pt": "Portugués", "ro": "Rumano",
        "sk": "Eslovaco",
    },
}
_TEXTS = {
    "en": {
        "languages_tab": "Languages", "rules_tab": "Rules",
        "intro": "Select the languages to check. They are downloaded from "
                 "GitHub (liblanguage project), only when you press Install.",
        "install": "Install", "remove": "Remove", "cancel": "Cancel",
        "included": "included", "installed": "installed",
        "outdated": "update available", "missing": "not installed",
        "downloading": "Downloading %s: %s of %s MB",
        "done": "Installed: %s.",
        "removed": "Removed: %s.",
        "cancelled": "Download cancelled.",
        "network": "%s could not be downloaded. Check the Internet connection.",
        "damaged": "The file of %s was damaged and has been discarded. Try again.",
        "write": "%s could not be saved. Check the free disk space.",
        "remove_failed": "%s could not be removed.",
        "error": "The checker does not work on this computer: %s",
        "decimal": ".",
    },
    "es": {
        "languages_tab": "Idiomas", "rules_tab": "Reglas",
        "intro": "Elija los idiomas que quiere corregir. Se descargan de "
                 "GitHub (proyecto liblanguage), solo al pulsar Instalar.",
        "install": "Instalar", "remove": "Quitar", "cancel": "Cancelar",
        "included": "incluido", "installed": "instalado",
        "outdated": "actualización disponible", "missing": "no instalado",
        "downloading": "Descargando %s: %s de %s MB",
        "done": "Instalado: %s.",
        "removed": "Quitado: %s.",
        "cancelled": "Descarga cancelada.",
        "network": "No se pudo descargar: %s. Revise la conexión a Internet.",
        "damaged": "El archivo llegó dañado y se descartó: %s. Pruebe otra vez.",
        "write": "No se pudo guardar: %s. Revise el espacio libre en el disco.",
        "remove_failed": "No se pudo quitar: %s.",
        "error": "El corrector no funciona en esta computadora: %s",
        "decimal": ",",
    },
}


def _setting(ctx, path, name):
    provider = ctx.ServiceManager.createInstanceWithContext(
        "com.sun.star.configuration.ConfigurationProvider", ctx)
    argument = PropertyValue()
    argument.Name = "nodepath"
    argument.Value = path
    access = provider.createInstanceWithArguments(
        "com.sun.star.configuration.ConfigurationAccess", (argument,))
    return access.getByName(name)


def _ui_language(ctx):
    try:
        locale = _setting(ctx, "/org.openoffice.Setup/L10N", "ooLocale") or ""
    except Exception:
        locale = ""
    language = locale.split("-", 1)[0]
    return language if language in _TEXTS else "en"


def _proxies(ctx):
    """Return the proxy of Tools > Options > Internet, None for the system's."""
    path = "/org.openoffice.Inet/Settings"
    try:
        kind = _setting(ctx, path, "ooInetProxyType")
        if kind == 0:
            return {}
        if kind == 2:
            host = _setting(ctx, path, "ooInetHTTPSProxyName")
            port = _setting(ctx, path, "ooInetHTTPSProxyPort")
            return {"https": "http://%s:%d" % (host, port or 80)} if host else {}
    except Exception:
        pass
    return None


class _MainThread(unohelper.Base, XCallback):
    """Calls a function in the main thread of LibreOffice."""

    def __init__(self, function):
        self._function = function

    def notify(self, data):
        self._function()


class Manager:
    """The state that outlives the dialog: the download that is running.

    *store* is a function that returns the ll_languages.Store, *changed* is
    called in the main thread after a language was installed (code, True) or
    removed (code, False), *checker* is for ll_rules_page.RulesView, and *log*
    writes to the debug log.
    """

    def __init__(self, store, changed, checker, log, error=""):
        self.checker = checker
        self.store = store
        self.changed = changed
        self.log = log
        self.error = error        # why nothing can be checked, or ""
        self.view = None
        self.current = None       # code that is being downloaded
        self.received = 0
        self.message = None       # (key of _TEXTS, codes) about the last operation
        self._cancel = threading.Event()

    def busy(self):
        return self.current is not None

    def cancel(self):
        self._cancel.set()

    def refresh(self):
        view = self.view
        if view is None:
            return
        try:
            view.show()
        except Exception:  # the dialog was closed
            self.view = None

    def install(self, ctx, codes):
        if self.busy() or not codes:
            return
        self._cancel.clear()
        self.current, self.received, self.message = codes[0], 0, None
        threading.Thread(target=self._run, args=(ctx, tuple(codes), _proxies(ctx)),
                         name="liblanguage-download", daemon=True).start()
        self.refresh()

    def _run(self, ctx, codes, proxies):
        callback = ctx.ServiceManager.createInstanceWithContext(
            "com.sun.star.awt.AsyncCallback", ctx)

        def post(function):
            callback.addCallback(_MainThread(function), None)

        done = []
        message = ("done", done)
        last = [0.0]

        def progress(received):
            self.received = received
            now = time.monotonic()
            if now - last[0] >= 0.25:
                last[0] = now
                post(self.refresh)

        def installed(code):
            try:
                self.changed(code, True)
            except Exception:
                self.log("configuring %r failed:\n%s" % (code, traceback.format_exc()))

        def finish():
            self.current, self.message = None, message
            self.refresh()

        try:
            for code in codes:
                self.current, self.received = code, 0
                try:
                    self.store().download(code, progress, self._cancel.is_set, proxies)
                except ll_languages.Cancelled:
                    message = ("cancelled", ())
                    break
                except ll_languages.DownloadError as exc:
                    self.log("download of %r failed: %s" % (code, exc))
                    message = (exc.reason, (code,))
                    break
                done.append(code)
                post(lambda code=code: installed(code))
        except Exception:
            self.log("download failed:\n" + traceback.format_exc())
            message = ("network", (self.current,))
        post(finish)

    def remove(self, codes):
        if self.busy() or not codes:
            return
        self.message = ("removed", codes)
        for code in codes:
            try:
                self.store().remove(code)
                self.changed(code, False)
            except Exception:
                self.log("removing %r failed:\n%s" % (code, traceback.format_exc()))
                self.message = ("remove_failed", (code,))
                break
        self.refresh()


class _Resizer(unohelper.Base, XWindowListener):
    """Tells the page its new size."""

    def __init__(self, function):
        self._function = function

    def windowResized(self, event):
        self._function(event.Width, event.Height)

    def windowMoved(self, event):
        pass

    def windowShown(self, event):
        pass

    def windowHidden(self, event):
        pass

    def disposing(self, source):
        pass


_TABS = ("languages_tab", "rules_tab")


class _View:
    """The controls of one open options page."""

    def __init__(self, manager, window, language):
        self.manager = manager
        self.window = window
        self.texts = _TEXTS[language]
        self.names = _NAMES[language]
        self.codes = ()
        self.items = ()
        self.updating = False  # the page is changing its own controls
        for name in _TABS:
            self.model(name).Label = self.texts[name]
        self.rules = ll_rules_page.RulesView(
            manager.checker, self.control, language, self.name, manager.log)
        self.open_tab("languages_tab")
        self.model("intro").Label = self.texts["intro"]
        self.model("remove").Label = self.texts["remove"]
        self.places = {}
        window.addWindowListener(_Resizer(self.resize))
        size = window.getPosSize()
        self.resize(size.Width, size.Height)

    def resize(self, width, height):
        """Use all the space of the dialog. LibreOffice sends 0 x 0 at first."""
        if width <= 0 or height <= 0:
            return
        try:
            unit = self.window.convertSizeToPixel(Size(1000, 1000), APPFONT)
            places = ll_layout.layout(width * 1000 // unit.Width, height * 1000 // unit.Height)
            for name, place in places.items():
                if self.places.get(name) != place:
                    self.model(name).setPropertyValues(
                        ("Height", "PositionX", "PositionY", "Width"),
                        (place[3], place[0], place[1], place[2]))
            self.places = places
        except Exception:
            self.manager.log("options page, size:\n" + traceback.format_exc())

    def control(self, name):
        return self.window.getControl(name)

    def model(self, name):
        return self.control(name).getModel()

    def name(self, code):
        return self.names.get(code, code)

    def megabytes(self, size):
        return ("%.1f" % (size / 1e6)).replace(".", self.texts["decimal"])

    def selected(self, states):
        store = self.manager.store()
        return [self.codes[i] for i in self.control("list").getSelectedItemsPos()
                if i < len(self.codes) and store.state(self.codes[i]) in states]

    def to_install(self):
        return self.selected((ll_languages.MISSING, ll_languages.OUTDATED))

    def to_remove(self):
        return self.selected((ll_languages.INSTALLED, ll_languages.OUTDATED))

    def tab(self):
        return _TABS[self.window.getModel().Step - 1]

    def open_tab(self, name):
        """The tabs are two buttons and the controls have the step of their tab.

        The tab control of the UNO dialogs is not used: in LibreOffice 26.2 it
        paints a tab over the other.
        """
        self.window.getModel().Step = _TABS.index(name) + 1
        for tab in _TABS:
            self.model(tab).State = int(tab == name)
        if name == "rules_tab":
            # Reading the rules of a language takes a moment: only if they are seen.
            self.handle("show")

    def handle(self, method):
        """An event of the controls of the rules."""
        if self.updating:
            return
        self.updating = True
        try:
            if method == "show":
                self.rules.show()
            else:
                self.rules.handle(method)
        except Exception:
            self.manager.log("rules, %s:\n%s" % (method, traceback.format_exc()))
        finally:
            self.updating = False

    def show(self):
        manager = self.manager
        store = manager.store()
        catalog = store.catalog["languages"]
        codes = tuple(sorted(set(catalog) | set(store.codes()), key=self.name))
        items = []
        for code in codes:
            text = "%s (%s)" % (self.name(code), self.texts[store.state(code)])
            if code in catalog:
                text += " – %s MB" % self.megabytes(catalog[code]["size"])
            items.append(text)
        items = tuple(items)
        if items != self.items:
            selection = self.control("list").getSelectedItemsPos()
            self.model("list").StringItemList = items
            self.codes, self.items = codes, items
            if selection:
                self.control("list").selectItemsPos(selection, True)

        busy = manager.busy()
        install = self.model("install")
        install.Label = self.texts["cancel" if busy else "install"]
        install.Enabled = busy or bool(self.to_install())
        self.model("remove").Enabled = not busy and bool(self.to_remove())
        self.control("progress").setVisible(busy and self.tab() == "languages_tab")
        status = ""
        if busy:
            size = catalog[manager.current]["size"]
            self.model("progress").ProgressValue = manager.received * 100 // size
            status = self.texts["downloading"] % (
                self.name(manager.current), self.megabytes(manager.received),
                self.megabytes(size))
        elif manager.message:
            key, about = manager.message
            status = self.texts[key]
            if about:
                status %= ", ".join(self.name(code) for code in about)
        elif manager.error:
            status = self.texts["error"] % manager.error
        self.model("status").Label = status


class LlOptionsHandler(unohelper.Base, XContainerWindowEventHandler, XServiceInfo):
    """Receives the events of dialogs/languages.xdl."""

    manager = None   # set by ll_proofreader

    def __init__(self, ctx, *args):
        self.ctx = ctx

    # --- XServiceInfo -----------------------------------------------------
    def getImplementationName(self):
        return IMPL_NAME_OPTIONS

    def supportsService(self, service_name):
        return service_name == IMPL_NAME_OPTIONS

    def getSupportedServiceNames(self):
        return (IMPL_NAME_OPTIONS,)

    # --- XContainerWindowEventHandler -------------------------------------
    def getSupportedMethodNames(self):
        return ("external_event", "select", "install", "remove", "language",
                "filter", "rule", "toggle", "enable", "disable", "default") + _TABS

    def callHandlerMethod(self, window, event, method):
        if method not in self.getSupportedMethodNames():
            return False
        manager = self.manager
        try:
            if method == "external_event":
                if event == "initialize":
                    if not manager.busy():
                        manager.message = None
                    manager.view = None   # filling the controls sends events
                    manager.view = _View(manager, window, _ui_language(self.ctx))
                    manager.refresh()
                elif event in ("ok", "back") and manager.view is not None:
                    manager.view.handle(event)
            elif manager.view is None:
                pass
            elif method == "select":
                manager.refresh()
            elif method == "install":
                if manager.busy():
                    manager.cancel()
                else:
                    manager.install(self.ctx, manager.view.to_install())
            elif method == "remove":
                manager.remove(manager.view.to_remove())
            elif method in _TABS:
                manager.view.open_tab(method)
                manager.refresh()
            else:
                manager.view.handle(method)
        except Exception:
            manager.log("options page, %s:\n%s" % (method, traceback.format_exc()))
        return True
