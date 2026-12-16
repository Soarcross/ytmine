"""Download one file over https with progress, into place only when it is complete."""

from __future__ import annotations

import hashlib
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

TIMEOUT = 60
CHUNK = 256 * 1024
MAX_BYTES = 400 * 1024 * 1024


class DownloadError(Exception):
    """The file could not be downloaded, or is not the file that was expected."""


def fetch_file(
    url: str,
    dest: Path,
    progress: Callable[[int, int], None] | None = None,
    sha256: str | None = None,
) -> Path:
    """Save `url` to `dest`. `progress(received, total)` is called as data arrives (total is 0
    when the server does not say). With `sha256`, anything else than that exact file fails."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "ytmine"})
    digest, received = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
            total = int(response.headers.get("Content-Length") or 0)
            with tmp.open("wb") as out:
                while chunk := response.read(CHUNK):
                    received += len(chunk)
                    if received > MAX_BYTES:
                        raise DownloadError("The file is larger than expected.")
                    out.write(chunk)
                    digest.update(chunk)
                    if progress:
                        progress(received, total)
        if total and received != total:
            raise DownloadError("The download was cut off. Try again.")
        if sha256 and digest.hexdigest() != sha256:
            raise DownloadError("The downloaded file is not the expected one.")
        os.replace(tmp, dest)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DownloadError(f"Download failed: {exc}") from exc
    finally:
        tmp.unlink(missing_ok=True)
    return dest
