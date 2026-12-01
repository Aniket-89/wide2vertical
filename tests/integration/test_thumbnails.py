"""Thumbnails against Postgres: service + stage tracking + list flag + image endpoint."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.deps import container_dep, db_session
from apps.api.main import create_app
from clipforge.adapters.blobstore.local import LocalBlobStore
from clipforge.adapters.eventbus.in_process import InProcessEventBus
from clipforge.adapters.fakes.infra import FakeClock, FakeJobQueue
from clipforge.adapters.fakes.pipeline import (
    FakeFetcher,
    FakeFrameGrabber,
    FakeResolver,
    FakeTranscriber,
)
from clipforge.adapters.misc import AllowAllQuota
from clipforge.domain.values import ClipPolicy, Platform, WorkspaceId
from clipforge.infra.config import get_settings
from clipforge.infra.db import models as m
from clipforge.infra.db.render_store import SqlRenderStore
from clipforge.infra.db.sources import SourceAdmin
from clipforge.infra.registry import Container
from clipforge.infra.seed import seed
from clipforge.ports.analysis import CandidateWindow
from clipforge.ports.pipeline import FetchFailed, ResolvedVideo

pytestmark = pytest.mark.db

WS = WorkspaceId(UUID(get_settings().default_workspace_id))
AUTH = {"Authorization": "Bearer test-token"}


def _container(tmp_path: Path, grabber: FakeFrameGrabber) -> Container:
    return Container(
        settings=get_settings(),
        clock=FakeClock(),
        blobs=LocalBlobStore(tmp_path / "blobs"),
        events=InProcessEventBus(),
        quota=AllowAllQuota(),
        resolvers=[FakeResolver(Platform.TWITCH)],
        fetcher=FakeFetcher(),
        transcriber=FakeTranscriber(),
        _queue=FakeJobQueue(),
        frames=grabber,
    )


@pytest.fixture
def video_id(db: Session) -> UUID:
    seed(db, get_settings())
    src = SourceAdmin(db, WS).add(Platform.TWITCH, "streamer", ClipPolicy.CAMPAIGN)
    store = SqlRenderStore(db, WS)
    rv = ResolvedVideo(
        Platform.TWITCH, "https://www.twitch.tv/videos/42", "42", "streamer", None, "t", 3600.0
    )
    v, _ = store.upsert_video(rv, src.id, False)
    store.set_video_status(v.id, "candidates_done")
    prof = store.get_scoring_profile(None)
    store.replace_candidates(
        v.id,
        prof.id,
        [
            CandidateWindow(100.0, 128.0, 120.0, 0.9, {"audio_energy": 0.8}, "loud"),
            CandidateWindow(300.0, 330.0, 900.0, 0.5, {}, "peak outside: use the middle"),
        ],
    )
    return v.id


def _client(db: Session, container: Container) -> TestClient:
    app = create_app()

    def _session() -> Iterator[Session]:
        yield db

    app.dependency_overrides[db_session] = _session
    app.dependency_overrides[container_dep] = lambda: container
    return TestClient(app)


def _stage(db: Session, video_id: UUID) -> m.Job | None:
    return db.scalars(
        select(m.Job).where(m.Job.video_id == video_id, m.Job.kind == "thumbnails")
    ).one_or_none()


def test_thumbnails_flow(db: Session, tmp_path: Path, video_id: UUID) -> None:
    grabber = FakeFrameGrabber()
    container = _container(tmp_path, grabber)
    client = _client(db, container)
    url = f"/api/v1/videos/{video_id}/candidates"

    cands = client.get(url, headers=AUTH).json()
    assert [c["thumbnail"] for c in cands] == [False, False]
    assert (
        client.get(f"/api/v1/candidates/{cands[0]['id']}/thumbnail", headers=AUTH).status_code
        == 404
    )

    assert container.thumbnail_service(db, WS).make(video_id) == 2
    assert grabber.calls == [[120.0, 315.0]]  # peak inside the clip, else the middle
    job = _stage(db, video_id)
    assert job is not None and job.status == "succeeded"
    v = db.get(m.Video, video_id)
    assert v is not None and v.status == "candidates_done"  # cosmetic: status untouched

    cands = client.get(url, headers=AUTH).json()
    assert [c["thumbnail"] for c in cands] == [True, True]
    img = client.get(f"/api/v1/candidates/{cands[0]['id']}/thumbnail", headers=AUTH)
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert img.content.startswith(b"\xff\xd8")
    assert client.get(f"/api/v1/candidates/{cands[0]['id']}/thumbnail").status_code == 401

    # second run (e.g. a re-score that finds the same moments): nothing to fetch
    assert container.thumbnail_service(db, WS).make(video_id) == 0
    assert len(grabber.calls) == 1


def test_partial_and_total_failure(db: Session, tmp_path: Path, video_id: UUID) -> None:
    partial = _container(tmp_path / "a", FakeFrameGrabber(skip=[315.0]))
    assert partial.thumbnail_service(db, WS).make(video_id) == 1
    job = _stage(db, video_id)
    assert job is not None and job.status == "succeeded"

    broken = _container(tmp_path / "b", FakeFrameGrabber(fail=True))
    with pytest.raises(FetchFailed):
        broken.thumbnail_service(db, WS).make(video_id)
    job = _stage(db, video_id)
    assert job is not None and job.status == "failed"  # never left "running"
