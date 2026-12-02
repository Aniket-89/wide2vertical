"""Optional YouTube sign-in for yt-dlp via an exported cookies.txt (owner decision 2026-12-02,
ADR-0042): age-restricted videos only download for a signed-in adult account.

This signs in as the owner's own (ideally spare) Google account; it doesn't bypass anything.
The file is a credential: it is only ever passed by path, never read into logs or errors.
yt-dlp rewrites the cookies file when it exits, so every run gets a private 0600 copy: the
original can stay read-only, and parallel runs can't clobber each other.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from clipforge.domain.values import Platform

AGE_GATE = "confirm your age"


@contextmanager
def cookie_args(cookies: Path | None, platform: Platform | None) -> Iterator[list[str]]:
    """``["--cookies", <private copy>]`` for YouTube when the file exists, else ``[]``."""
    if cookies is None or platform is not Platform.YOUTUBE or not cookies.is_file():
        yield []
        return
    fd, tmp = tempfile.mkstemp(prefix="ytc-", suffix=".txt")  # created 0600
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(cookies.read_bytes())
        yield ["--cookies", tmp]
    finally:
        Path(tmp).unlink(missing_ok=True)


def explain(message: str, cookies: Path | None) -> str:
    """Turn yt-dlp's age-gate error into something actionable."""
    if AGE_GATE not in message.lower():
        return message
    if cookies is not None and cookies.is_file():
        return (
            "YouTube says this video is age-restricted and the saved sign-in was refused. "
            "Export fresh cookies from a signed-in, age-verified account (see the README)."
        )
    return (
        "YouTube only shows this video to signed-in adults. To allow it, save a YouTube "
        "cookies file as secrets/youtube-cookies.txt (see the README)."
    )
