"""FrameGrabbers: one still per moment for the review list's thumbnails.

- YouTube: resolve a low-res video-only stream URL once, then ``ffmpeg -ss T -i URL`` per
  frame. ffmpeg seeks with HTTP range requests, so each still costs ~1 s and a few hundred KB.
- Twitch / Kick (HLS): ffmpeg can't seek in these playlists (ADR-0031), so download only the
  segment that contains T and take the frame from it.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

import structlog

from clipforge.adapters.media.sections import (
    MAX_PLAYLIST_BYTES,
    MAX_SEGMENT_BYTES,
    HlsSegmentFetcher,
    best_variant,
    parse_media_playlist,
    select_segments,
)
from clipforge.adapters.proc import ProcError, run, safe_url_arg
from clipforge.adapters.resolvers.urls import EXTRACTOR
from clipforge.adapters.ytdlp_cookies import cookie_args, explain
from clipforge.domain.values import Platform
from clipforge.ports.pipeline import FetchFailed, ResolvedVideo

log = structlog.get_logger(__name__)


def still_args(src: str, offset_s: float, out: Path, max_height: int) -> list[str]:
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{max(0.0, offset_s):.3f}", "-i", src,
        "-frames:v", "1", "-vf", f"scale=-2:{int(max_height)}", "-q:v", "4",
        str(out),
    ]  # fmt: skip


def _still(src: str, offset_s: float, out: Path, max_height: int, timeout_s: float) -> bool:
    try:
        run(still_args(src, offset_s, out, max_height), timeout_s=timeout_s)
    except ProcError as exc:
        log.warning("still_failed", offset_s=round(offset_s, 1), error=str(exc)[:200])
        return False
    return out.exists() and out.stat().st_size > 0


class YtDlpFrameGrabber:
    def __init__(
        self,
        resolve_timeout_s: float = 90,
        frame_timeout_s: float = 60,
        cookies: Path | None = None,
    ) -> None:
        self.resolve_timeout_s = resolve_timeout_s
        self.frame_timeout_s = frame_timeout_s
        self.cookies = cookies  # YouTube sign-in for age-restricted videos (ADR-0042)

    def stream_url(self, video: ResolvedVideo, max_height: int) -> str:
        h = int(max_height)
        args = [sys.executable, "-m", "yt_dlp", "--quiet", "--no-warnings", "--no-playlist", "-g",
                "-f", f"bv*[height<={h}]/b[height<={h}]/b",
                "--use-extractors", EXTRACTOR[video.platform]]  # fmt: skip
        try:
            with cookie_args(self.cookies, video.platform) as auth:
                out = run([*args, *auth, "--", safe_url_arg(video.url)],
                          timeout_s=self.resolve_timeout_s)  # fmt: skip
            lines = out.stdout.strip().splitlines()
        except ProcError as exc:
            msg = explain(str(exc), self.cookies)
            raise FetchFailed(f"could not resolve stream URL: {msg}") from exc
        if not lines or not lines[0].startswith("https://"):
            raise FetchFailed("yt-dlp returned no https stream URL")
        return lines[0]

    def grab(
        self, video: ResolvedVideo, times_s: Sequence[float], workdir: Path, max_height: int
    ) -> dict[float, Path]:
        url = self.stream_url(video, max_height)
        out: dict[float, Path] = {}
        for i, t in enumerate(times_s):
            path = workdir / f"still{i:03d}.jpg"
            # one retry: this network sometimes drops long-lived TLS connections
            if any(_still(url, t, path, max_height, self.frame_timeout_s) for _ in range(2)):
                out[t] = path
        return out


class HlsFrameGrabber:
    def __init__(self, fetcher: HlsSegmentFetcher | None = None, frame_timeout_s: float = 60):
        self.fetcher = fetcher or HlsSegmentFetcher()
        self.frame_timeout_s = frame_timeout_s

    def grab(
        self, video: ResolvedVideo, times_s: Sequence[float], workdir: Path, max_height: int
    ) -> dict[float, Path]:
        f = self.fetcher
        url = f.playlist_url(video, max_height)
        text = f.get_bytes(url, MAX_PLAYLIST_BYTES).decode("utf-8", "replace")
        if "#EXT-X-STREAM-INF" in text:
            variant = best_variant(text, url, max_height)
            if variant is None:
                raise FetchFailed("no HLS variant at or below the requested height")
            url = variant
            text = f.get_bytes(url, MAX_PLAYLIST_BYTES).decode("utf-8", "replace")
        segments = parse_media_playlist(text, url)
        out: dict[float, Path] = {}
        for i, t in enumerate(times_s):
            hit = select_segments(segments, t, t + 0.01)
            if not hit:
                continue
            seg = hit[0]
            part = workdir / f"seg{i:03d}{'.mp4' if seg.map_uri else '.ts'}"
            try:
                with part.open("wb") as fh:
                    if seg.map_uri:
                        fh.write(f.get_bytes(seg.map_uri, MAX_SEGMENT_BYTES))
                    fh.write(f.get_bytes(seg.uri, MAX_SEGMENT_BYTES))
            except FetchFailed as exc:
                log.warning("segment_failed", t=round(t, 1), error=str(exc)[:200])
                continue
            path = workdir / f"still{i:03d}.jpg"
            if _still(str(part), t - seg.start_s, path, max_height, self.frame_timeout_s):
                out[t] = path
            part.unlink(missing_ok=True)
        return out


class RoutingFrameGrabber:
    def __init__(
        self,
        youtube: YtDlpFrameGrabber | None = None,
        hls: HlsFrameGrabber | None = None,
        cookies: Path | None = None,
    ) -> None:
        self.youtube = youtube or YtDlpFrameGrabber(cookies=cookies)
        self.hls = hls or HlsFrameGrabber()

    def grab(
        self, video: ResolvedVideo, times_s: Sequence[float], workdir: Path, max_height: int
    ) -> dict[float, Path]:
        if video.platform is Platform.YOUTUBE:
            return self.youtube.grab(video, times_s, workdir, max_height)
        return self.hls.grab(video, times_s, workdir, max_height)
