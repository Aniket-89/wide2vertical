from __future__ import annotations

from pathlib import Path
from uuid import UUID

from clipforge.adapters.media.frames import still_args
from clipforge.domain.values import WorkspaceId
from clipforge.services.thumbnails import thumb_key, thumb_time

WS = WorkspaceId(UUID("01936f00-0000-7000-8000-000000000001"))
VID = UUID("01936f00-0000-7000-8000-0000000000aa")


def test_thumb_time_prefers_peak_inside_the_clip() -> None:
    assert thumb_time(100, 130, {"peak_s": 121.04}) == 121.0
    assert thumb_time(100, 130, {"peak_s": 500}) == 115.0  # outside: middle
    assert thumb_time(100, 131, {}) == 115.5
    assert thumb_time(100, 130, {"peak_s": "x"}) == 115.0


def test_thumb_key_is_stable_per_time_and_scoped() -> None:
    a = thumb_key(WS, VID, 121.0)
    assert a == thumb_key(WS, VID, 121.0)
    assert a.value.endswith("/thumbs/1210.jpg") and a.workspace_id == WS


def test_still_args_are_a_bounded_single_frame() -> None:
    args = still_args("https://x/v.mp4", -1, Path("o.jpg"), 360)
    assert args[args.index("-ss") + 1] == "0.000"
    assert args[args.index("-frames:v") + 1] == "1"
    assert "scale=-2:360" in args
