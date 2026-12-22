# -*- coding: utf-8 -*-
"""Language packs of the extension: which ones there are, download and removal.

A pack is one ``language.llpack`` file. It can come inside the extension
(``data/<code>/``) or be downloaded into the user's LibreOffice profile, where
it survives updates of the extension. ``languages.json`` (see
tools/update_catalog.py) lists the packs of the liblanguage release that this
extension uses, with their size and SHA-256.

Nothing here needs UNO, so that it can be tested alone.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request

PACK_NAME = "language.llpack"
TIMEOUT = 30            # seconds without an answer
CHUNK = 1 << 16

INCLUDED = "included"    # inside the extension
INSTALLED = "installed"  # in the profile
OUTDATED = "outdated"    # in the profile, but it is not the file of the catalog
MISSING = "missing"

# Where Linux distributions keep their certificates, for a Python that was
# built with another path (like the one of the official LibreOffice builds).
_CA_FILES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/ca-bundle.pem",
    "/etc/ssl/cert.pem",
)


class DownloadError(Exception):
    """``reason`` is "network", "damaged" or "write"."""

    def __init__(self, reason, detail=""):
        super().__init__("%s: %s" % (reason, detail) if detail else reason)
        self.reason = reason


class Cancelled(Exception):
    pass


def load_catalog(path):
    """Read languages.json: {"release", "url", "languages": {code: {...}}}."""
    with open(path, "r", encoding="utf-8") as handle:
        catalog = json.load(handle)
    for code, entry in catalog["languages"].items():
        if not (code.isalpha() and code.islower() and int(entry["size"]) > 0
                and len(entry["sha256"]) == 64):
            raise ValueError("invalid catalog entry %r" % code)
    return catalog


def _check_url(url):
    parts = urllib.parse.urlsplit(url)
    local = parts.scheme == "http" and parts.hostname == "127.0.0.1"  # the tests
    if parts.scheme != "https" and not local:
        raise DownloadError("network", "not an HTTPS address: %s" % url)


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _ssl_context():
    context = ssl.create_default_context()
    if not context.cert_store_stats()["x509_ca"]:
        paths = ssl.get_default_verify_paths()
        if not paths.cafile:
            for path in _CA_FILES:
                if os.path.isfile(path):
                    context.load_verify_locations(cafile=path)
                    break
    return context


def _open(url, proxies):
    _check_url(url)
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler(proxies),
        urllib.request.HTTPSHandler(context=_ssl_context()),
        _Redirects())
    return opener.open(url, timeout=TIMEOUT)


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Store:
    """The packs inside the extension and in the profile."""

    def __init__(self, included_root, user_root, catalog):
        self.included_root = included_root
        self.user_root = user_root
        self.catalog = catalog
        self._hashes = {}

    def _included_dir(self, code):
        path = os.path.join(self.included_root, code)
        if any(os.path.isfile(os.path.join(path, name))
               for name in (PACK_NAME, "grammar.xml")):
            return path
        return None

    def _user_pack(self, code):
        if not self.user_root:
            return None
        return os.path.join(self.user_root, code, PACK_NAME)

    def data_dir(self, code):
        """Return the directory with the data of *code*, or None."""
        included = self._included_dir(code)
        if included:
            return included
        pack = self._user_pack(code)
        return os.path.dirname(pack) if pack and os.path.isfile(pack) else None

    def codes(self):
        """Return the languages that have data, sorted."""
        names = set(self.catalog["languages"])
        try:
            names.update(os.listdir(self.included_root))
        except OSError:
            pass
        return tuple(sorted(
            name for name in names
            if name.isalpha() and name.islower() and self.data_dir(name)))

    def state(self, code):
        if self._included_dir(code):
            return INCLUDED
        pack = self._user_pack(code)
        try:
            info = os.stat(pack) if pack else None
        except OSError:
            info = None
        if info is None:
            return MISSING
        entry = self.catalog["languages"].get(code)
        if entry is None or info.st_size != entry["size"]:
            return OUTDATED
        key = (info.st_mtime_ns, info.st_size)
        if self._hashes.get(code, (None,))[0] != key:
            self._hashes[code] = (key, _sha256(pack))
        return INSTALLED if self._hashes[code][1] == entry["sha256"] else OUTDATED

    def download(self, code, progress=None, cancelled=None, proxies=None):
        """Download the pack of *code*, check it and put it in place.

        The pack that was there stays until the new one is complete and has the
        expected SHA-256. *progress* gets the bytes received so far;
        *cancelled* returns True to stop. *proxies* is a dictionary like the
        one of urllib, or None for those of the system.
        """
        entry = self.catalog["languages"][code]
        pack = self._user_pack(code)
        if pack is None:
            raise DownloadError("write", "the user profile was not found")
        partial = pack + ".part"
        url = self.catalog["url"] + code + ".llpack"
        digest = hashlib.sha256()
        received = 0
        try:
            try:
                os.makedirs(os.path.dirname(pack), exist_ok=True)
                output = open(partial, "wb")
            except OSError as exc:
                raise DownloadError("write", str(exc))
            with output:
                try:
                    response = _open(url, proxies)
                except (OSError, http.client.HTTPException, ValueError) as exc:
                    raise DownloadError("network", str(exc))
                with response:
                    while True:
                        if cancelled is not None and cancelled():
                            raise Cancelled()
                        try:
                            chunk = response.read1(CHUNK)
                        except (OSError, http.client.HTTPException) as exc:
                            raise DownloadError("network", str(exc))
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > entry["size"]:
                            raise DownloadError("damaged", "larger than expected")
                        digest.update(chunk)
                        try:
                            output.write(chunk)
                        except OSError as exc:
                            raise DownloadError("write", str(exc))
                        if progress is not None:
                            progress(received)
            if received != entry["size"]:
                raise DownloadError("network", "the connection was cut")
            if digest.hexdigest() != entry["sha256"]:
                raise DownloadError("damaged", "wrong SHA-256")
            try:
                os.replace(partial, pack)
            except OSError as exc:
                raise DownloadError("write", str(exc))
        except BaseException as exc:
            self._discard(partial)
            if isinstance(exc, DownloadError) and cancelled is not None and cancelled():
                raise Cancelled()   # the error does not matter any more
            raise

    def _discard(self, path):
        """Delete a file of ours, and its directory if nothing else is there."""
        for delete, target in ((os.remove, path), (os.rmdir, os.path.dirname(path))):
            try:
                delete(target)
            except OSError:
                pass

    def remove(self, code):
        """Delete the downloaded pack of *code* (never one of the extension)."""
        pack = self._user_pack(code)
        if pack and os.path.isfile(pack):
            os.remove(pack)
            self._discard(pack)
