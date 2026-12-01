"""Thumbnails for the review list: one still per candidate, taken at the moment's peak.

Stills are blobs keyed by VOD time (not candidate id), so a re-score that finds the same
moment reuses them. No database rows: whether a thumbnail exists is whether the blob does.
Best effort: a failed still leaves that row without a picture; it never fails the video.
"""

from __future__ import annotations

import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

import structlog

from clipforge.domain.values import BlobKey, JobStatus, Stage, WorkspaceId
from clipforge.ports.analysis import AnalysisStore
from clipforge.ports.infra import BlobStore
from clipforge.ports.pipeline import PipelineStore, ResolvedVideo
from clipforge.ports.render import FrameGrabber
from clipforge.services._common import require_not_retired, require_video

log = structlog.get_logger(__name__)

THUMB_HEIGHT = 360
MAX_THUMBS = 50  # matches the review list's default page


class ThumbnailStore(PipelineStore, AnalysisStore, Protocol):
    pass


def thumb_time(start_s: float, end_s: float, components: Mapping[str, Any]) -> float:
    """The moment's signal peak when it lies inside the clip, else the middle.
    Rounded to 0.1 s so the blob key is stable."""
    peak = components.get("peak_s")
    t = float(peak) if isinstance(peak, int | float) and start_s <= peak <= end_s else None
    return round(t if t is not None else (start_s + end_s) / 2, 1)


def thumb_key(workspace_id: WorkspaceId, video_id: UUID, t: float) -> BlobKey:
    return BlobKey.for_workspace(
        workspace_id, "videos", str(video_id), "thumbs", f"{round(t * 10)}.jpg"
    )


class ThumbnailService:
    def __init__(self, store: ThumbnailStore, grabber: FrameGrabber, blobs: BlobStore) -> None:
        self.store = store
        self.grabber = grabber
        self.blobs = blobs

    def make(self, video_id: UUID) -> int:
        """Grab the missing stills for this video's candidates. Returns how many were added."""
        video = require_video(self.store, video_id)
        require_not_retired(self.store, video, Stage.THUMBNAILS)
        ws = self.store.workspace_id
        times = sorted(
            {
                thumb_time(c.start_s, c.end_s, c.components)
                for c in self.store.list_candidates(video_id, limit=MAX_THUMBS)
            }
        )
        todo = [t for t in times if not self.blobs.exists(thumb_key(ws, video_id, t))]
        if not todo:
            return 0
        # Stage tracking without touching the video's status: thumbnails are cosmetic.
        run_id = self.store.begin_stage(video_id, Stage.THUMBNAILS, f"{len(todo)}")
        rv = ResolvedVideo(
            video.platform,
            video.url,
            video.external_id,
            video.channel_handle or "",
            video.channel_id,
            "",
            video.duration_s,
        )
        made = 0
        try:
            with tempfile.TemporaryDirectory(prefix="clipforge-thumbs-") as tmp:
                stills = self.grabber.grab(rv, todo, Path(tmp), THUMB_HEIGHT)
                for t, path in stills.items():
                    self.blobs.put(thumb_key(ws, video_id, t), path)
                    made += 1
        except Exception as exc:  # never leave the stage "running" (the UI polls on it)
            self.store.end_stage(run_id, JobStatus.FAILED, f"{type(exc).__name__}: {exc}"[:2000])
            raise
        self.store.end_stage(run_id, JobStatus.SUCCEEDED)
        log.info("thumbnails_made", wanted=len(todo), made=made)
        return made
