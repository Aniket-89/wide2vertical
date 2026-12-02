"""YouTube cookies for age-restricted videos (ADR-0042)."""

from __future__ import annotations

from pathlib import Path

from clipforge.adapters.fetchers.ytdlp import YtDlpFetcher
from clipforge.adapters.ytdlp_cookies import cookie_args, explain
from clipforge.domain.values import Platform

AGE = "ERROR: [youtube] abc: Sign in to confirm your age. This video may be inappropriate"


def test_youtube_gets_a_private_copy_that_is_removed_afterwards(tmp_path: Path) -> None:
    src = tmp_path / "youtube-cookies.txt"
    src.write_text("# Netscape HTTP Cookie File\n")
    with cookie_args(src, Platform.YOUTUBE) as args:
        assert args[0] == "--cookies" and Path(args[1]) != src
        copy = Path(args[1])
        assert copy.read_text() == src.read_text()
    assert not copy.exists()  # yt-dlp rewrites its copy; the original is never touched
    assert src.exists()


def test_no_cookies_for_other_platforms_or_a_missing_file(tmp_path: Path) -> None:
    src = tmp_path / "c.txt"
    src.write_text("x")
    with cookie_args(src, Platform.TWITCH) as args:
        assert args == []
    with cookie_args(tmp_path / "missing.txt", Platform.YOUTUBE) as args:
        assert args == []
    with cookie_args(None, Platform.YOUTUBE) as args:
        assert args == []


def test_age_gate_error_says_what_to_do(tmp_path: Path) -> None:
    assert "secrets/youtube-cookies.txt" in explain(AGE, None)
    present = tmp_path / "c.txt"
    present.write_text("x")
    assert "fresh cookies" in explain(AGE, present)
    assert explain("HTTP Error 404", None) == "HTTP Error 404"


def test_fetcher_puts_the_cookie_args_before_the_url(tmp_path: Path) -> None:
    args = YtDlpFetcher(hls_via_ffmpeg=False).build_args(
        "https://www.youtube.com/watch?v=jNQXAC9IVRw",
        tmp_path,
        Platform.YOUTUBE,
        ["--cookies", "/tmp/c.txt"],
    )
    i = args.index("--cookies")
    assert args[i + 1] == "/tmp/c.txt" and i < args.index("--")
