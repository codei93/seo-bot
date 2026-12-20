"""Fetch the text content of a site-supplied file, local or remote.

A site's facts file and its voice/reference files are prepared and uploaded by
an operator (or, later, an admin panel) outside this bot entirely; the
database only ever stores *where* each one lives — a plain filesystem path, or
an http(s) URL if it's hosted elsewhere (object storage, a CDN). This is the
one place that distinction is resolved. Every caller gets back either the
file's text or a clear `FetchError`; what to do with a failure (treat a
missing reference as optional and degrade, or treat a missing facts file as
fatal) is each caller's own call, not this module's.
"""

from __future__ import annotations

from pathlib import Path

import requests

# Generous but bounded — these are small operator-authored files, not downloads.
_TIMEOUT = 15


class FetchError(OSError):
    """Raised when a referenced file cannot be read, local or remote."""


def is_remote(location: str) -> bool:
    """Whether *location* is an http(s) URL rather than a filesystem path."""
    return location.startswith(("http://", "https://"))


def fetch_text(location: str, *, timeout: int = _TIMEOUT) -> str:
    """Return the text content at *location* (a filesystem path or http(s) URL).

    Raises `FetchError` on anything that stops the content from being read —
    a missing/empty location, a 4xx/5xx response, a network error, a missing
    local file, a permissions error — always with the location named, so the
    caller's own error (or its silent degrade) is traceable back to it.
    """
    if not location:
        raise FetchError("no location given")
    if is_remote(location):
        try:
            resp = requests.get(location, timeout=timeout)
            resp.raise_for_status()
        except requests.RequestException as err:
            raise FetchError(f"could not fetch {location}: {err}") from err
        return resp.text
    try:
        return Path(location).read_text(encoding="utf-8")
    except OSError as err:
        raise FetchError(f"could not read {location}: {err}") from err
