"""The DHTMLX Gantt library of the chart, put inside the page so the page loads nothing from outside.

The files come once from the DHTMLX CDN and are kept in a cache folder. The CDN has no address for a
fixed version, so the files are checked against the SHA-256 of a version that was checked by hand:
a changed file is refused. A new version of the library means a new LIBRARY_VERSION and new hashes.
"""

import hashlib
import os
import re

import requests

LIBRARY_VERSION = "9.0.15"
LIBRARY_URL = "https://cdn.dhtmlx.com/gantt/9.0/"
# The SHA-256 of each file of LIBRARY_VERSION
LIBRARY_FILES = {
    "dhtmlxgantt.js": "673262272e966bcf04dd37e956bea0db57e53ab82d590046820b06730e02f77a",
    "dhtmlxgantt.css": "e898c3687f229942fb9c5255e43db0df70ad5c10e1edf01acd6af780aadab873",
}
LIBRARY_MAX_BYTES = 5 * 1024 * 1024  # the largest file that is downloaded; the files are below 1 MB


class LibraryError(Exception):
    """The library could not be downloaded, or a file is not the checked version."""


def cache_dir():
    """Return the folder of the library files: under XDG_CACHE_HOME, or ~/.cache, then jira-smurf."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "jira-smurf", f"dhtmlx-gantt-{LIBRARY_VERSION}")


def is_checked(content, name):
    """Return True if content has the SHA-256 of the file name of LIBRARY_VERSION."""
    return hashlib.sha256(content).hexdigest() == LIBRARY_FILES[name]


def download(name):
    """Return the bytes of a library file from the CDN, at most LIBRARY_MAX_BYTES."""
    try:
        with requests.get(LIBRARY_URL + name, timeout=60, stream=True, allow_redirects=False) as resp:
            resp.raise_for_status()
            if resp.is_redirect:
                raise LibraryError(f"{LIBRARY_URL + name} redirects to {resp.headers.get('Location', '')}")
            content = b""
            for chunk in resp.iter_content(64 * 1024):
                content += chunk
                if len(content) > LIBRARY_MAX_BYTES:
                    raise LibraryError(f"{LIBRARY_URL + name} is larger than {LIBRARY_MAX_BYTES // 1024 // 1024} MB")
    except requests.RequestException as e:
        raise LibraryError(f"could not download {LIBRARY_URL + name}: {e}") from e
    return content


def library_files():
    """Return {file name: text} of the checked library, from the cache, downloading a file that is not there.

    A cached file that is not the checked version is downloaded again. A downloaded file that is not the
    checked version raises LibraryError and is not kept.
    """
    folder = cache_dir()
    files = {}
    for name in LIBRARY_FILES:
        path = os.path.join(folder, name)
        content = None
        if os.path.exists(path):
            with open(path, "rb") as f:
                content = f.read()
        if content is None or not is_checked(content, name):
            content = download(name)
            if not is_checked(content, name):
                raise LibraryError(
                    f"{LIBRARY_URL + name} is not dhtmlxGantt {LIBRARY_VERSION}: its SHA-256 is "
                    f"{hashlib.sha256(content).hexdigest()}, not {LIBRARY_FILES[name]}. DHTMLX may have "
                    f"published a new version, or the file was changed. The file is not used.")
            os.makedirs(folder, exist_ok=True)
            with open(path + ".part", "wb") as f:
                f.write(content)
            os.replace(path + ".part", path)
        files[name] = content.decode("utf-8")
    return files


# The stylesheet loads the Inter font from Google; without it, the page uses the next font of the list
WEB_FONT = re.compile(r"@font-face\{[^}]*https://fonts\.gstatic\.com[^}]*\}")


def inline_css(css):
    """Return the stylesheet for a <style> element: without fonts from the web, and unable to end the element."""
    return WEB_FONT.sub("", css).replace("</", "<\\/")


def inline_js(js):
    """Return the script for a <script> element, unable to end the element or start an HTML comment."""
    return js.replace("</", "<\\/").replace("<!--", "<\\!--")
