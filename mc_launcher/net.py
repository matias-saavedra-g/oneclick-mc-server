"""Small HTTP helpers built on the standard library (no third-party deps)."""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from . import __version__

USER_AGENT = f"oneclick-mc-server/{__version__} (+https://github.com/matias-saavedra-g/oneclick-mc-server)"
TIMEOUT = 30

# progress(done_bytes, total_bytes_or_0, label)
Progress = Optional[Callable[[int, int, str], None]]


class DownloadError(RuntimeError):
    pass


def _request(url: str, accept: str | None = None) -> urllib.request.Request:
    headers = {"User-Agent": USER_AGENT}
    if accept:
        headers["Accept"] = accept
    return urllib.request.Request(url, headers=headers)


def get_text(url: str, accept: str | None = None) -> str:
    with urllib.request.urlopen(_request(url, accept), timeout=TIMEOUT) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        return resp.read().decode(charset, errors="replace")


def get_json(url: str):
    return json.loads(get_text(url, accept="application/json"))


def download(
    url: str,
    dest: Path,
    *,
    sha1: str | None = None,
    sha256: str | None = None,
    progress: Progress = None,
    label: str = "",
) -> Path:
    """Download `url` to `dest` atomically, verifying a checksum when given."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    h1 = hashlib.sha1() if sha1 else None
    h256 = hashlib.sha256() if sha256 else None
    label = label or dest.name
    try:
        with urllib.request.urlopen(_request(url), timeout=TIMEOUT) as resp, open(tmp, "wb") as fh:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if h1:
                    h1.update(chunk)
                if h256:
                    h256.update(chunk)
                if progress:
                    progress(done, total, label)
        if h1 and h1.hexdigest().lower() != sha1.lower():
            raise DownloadError(f"SHA-1 mismatch for {label}: expected {sha1}, got {h1.hexdigest()}")
        if h256 and h256.hexdigest().lower() != sha256.lower():
            raise DownloadError(f"SHA-256 mismatch for {label}: expected {sha256}, got {h256.hexdigest()}")
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return dest
