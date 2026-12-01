"""Instagram Reels publisher against a fake Graph API (Facebook-Login variant)."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from clipforge.adapters.publishers import instagram as ig
from clipforge.ports.publish import PublishError, PublishRequest

CREDS = ig.InstagramCredentials("IG1", "me", "PAGE-TOKEN", "USER-TOKEN", "2027-01-30").dumps()
UPLOAD = "https://rupload.facebook.com/ig-api-upload/v27.0/C1"


class FakeGraph:
    def __init__(
        self,
        *,
        statuses: tuple[str, ...] = ("IN_PROGRESS", "FINISHED"),
        upload_fail_once: bool = False,
        page_token_insights: bool = True,
    ) -> None:
        self.statuses = list(statuses)
        self.upload_fail_once = upload_fail_once
        self.page_token_insights = page_token_insights
        self.caption = ""
        self.uploaded = b""
        self.upload_headers: dict[str, str] = {}
        self.published: list[str] = []
        self.auth: set[str] = set()

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        auth = req.headers.get("authorization", "")
        self.auth.add(auth)
        if url == f"{ig.GRAPH}/IG1/media" and req.method == "POST":
            form = parse_qs(req.content.decode())
            assert form["media_type"] == ["REELS"] and form["upload_type"] == ["resumable"]
            self.caption = form["caption"][0]
            return httpx.Response(200, json={"id": "C1", "uri": UPLOAD})
        if url == UPLOAD:
            if self.upload_fail_once:
                self.upload_fail_once = False
                return httpx.Response(503, json={"debug_info": {"message": "busy"}})
            self.upload_headers = dict(req.headers)
            self.uploaded = req.content
            return httpx.Response(200, json={"success": True, "message": "Upload successful."})
        if url.startswith(f"{ig.GRAPH}/C1?"):
            code = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            return httpx.Response(200, json={"status_code": code, "status": f"{code}: detail"})
        if url == f"{ig.GRAPH}/IG1/media_publish":
            self.published.append(parse_qs(req.content.decode())["creation_id"][0])
            return httpx.Response(200, json={"id": "M1"})
        if url.startswith(f"{ig.GRAPH}/M1?fields=permalink"):
            return httpx.Response(200, json={"permalink": "https://www.instagram.com/reel/abc/"})
        if url.startswith(f"{ig.GRAPH}/M1?fields=like_count"):
            return httpx.Response(200, json={"like_count": 7, "comments_count": 2})
        if url.startswith(f"{ig.GRAPH}/M1/insights"):
            if auth == "OAuth PAGE-TOKEN" and not self.page_token_insights:
                return httpx.Response(400, json={"error": {"code": 10, "message": "no perm"}})
            rows = [
                {"name": "views", "values": [{"value": 1500}]},
                {"name": "reach", "values": [{"value": 900}]},
                {"name": "shares", "values": [{"value": 4}]},
            ]
            return httpx.Response(200, json={"data": rows})
        return httpx.Response(404, json={"error": {"code": 803, "message": "unknown " + url}})


def _pub(fake: FakeGraph, **kw: object) -> ig.InstagramPublisher:
    t = [0.0]

    def sleep(s: float) -> None:
        t[0] += s

    return ig.InstagramPublisher(
        httpx.Client(transport=httpx.MockTransport(fake)),
        sleep=sleep,
        clock=lambda: t[0],
        **kw,  # type: ignore[arg-type]
    )


def _file(tmp_path: Path, data: bytes = b"\x00mp4" * 1000) -> Path:
    f = tmp_path / "final.mp4"
    f.write_bytes(data)
    return f


def test_reel_upload_waits_for_processing_then_publishes(tmp_path: Path) -> None:
    fake = FakeGraph(upload_fail_once=True)
    f = _file(tmp_path)
    res = _pub(fake).publish(
        PublishRequest(f, "Huge play", "watch\n\nClip: twitch.tv/a", "public"), CREDS
    )
    assert res.external_id == "M1" and res.url == "https://www.instagram.com/reel/abc/"
    assert fake.uploaded == f.read_bytes()  # retried after the 503, sent once whole
    assert fake.upload_headers["offset"] == "0"
    assert fake.upload_headers["file_size"] == str(f.stat().st_size)
    assert fake.caption == "Huge play\n\nwatch\n\nClip: twitch.tv/a"
    assert fake.published == ["C1"]
    assert fake.auth == {"OAuth PAGE-TOKEN"}  # the non-expiring Page token posts


def test_processing_error_is_reported_and_nothing_is_published(tmp_path: Path) -> None:
    fake = FakeGraph(statuses=("IN_PROGRESS", "ERROR"))
    with pytest.raises(PublishError, match="couldn't process"):
        _pub(fake).publish(PublishRequest(_file(tmp_path), "t", "d", "public"), CREDS)
    assert fake.published == []


def test_gives_up_waiting_without_publishing(tmp_path: Path) -> None:
    fake = FakeGraph(statuses=("IN_PROGRESS",))
    with pytest.raises(PublishError, match="still processing"):
        _pub(fake, max_wait_s=60, poll_every_s=15).publish(
            PublishRequest(_file(tmp_path), "t", "d", "public"), CREDS
        )
    assert fake.published == []


def test_refusal_names_metas_reason_without_the_token(tmp_path: Path) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        body = {"error": {"code": 190, "message": "Invalid OAuth access token"}}
        return httpx.Response(400, json=body)

    p = ig.InstagramPublisher(httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(PublishError) as err:
        p.publish(PublishRequest(_file(tmp_path), "t", "d", "public"), CREDS)
    assert "code=190" in str(err.value) and "PAGE-TOKEN" not in str(err.value)


def test_stats_fall_back_to_the_user_token_for_insights() -> None:
    fake = FakeGraph(page_token_insights=False)
    s = _pub(fake).stats(["M1"], CREDS)["M1"]
    assert (s.views, s.likes, s.comments) == (1500, 7, 2)
    assert s.extra == {"reach": 900, "shares": 4}


def test_caption_trimming_keeps_the_credit() -> None:
    cap = ig.build_caption("Title", "x" * 5000 + "\n\nClip: twitch.tv/streamer")
    assert len(cap) <= ig.CAPTION_MAX
    assert cap.startswith("Title\n\n") and cap.endswith("Clip: twitch.tv/streamer")
    assert ig.build_caption("Only title", "") == "Only title"


def test_connect_lists_only_pages_with_a_linked_instagram_account() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if "oauth/access_token" in str(req.url):
            q = parse_qs(req.url.query.decode())
            assert q["grant_type"] == ["fb_exchange_token"] and q["fb_exchange_token"] == ["SHORT"]
            return httpx.Response(200, json={"access_token": "LONG", "expires_in": 5183944})
        assert req.headers["authorization"] == "OAuth LONG"
        pages = [
            {"name": "No IG page", "access_token": "P0"},
            {
                "name": "My page",
                "access_token": "P1",
                "instagram_business_account": {"id": "IG9", "username": "me"},
            },
        ]
        return httpx.Response(200, json={"data": pages})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    token, _ = ig.exchange_long_lived("app", "secret", "SHORT", http)
    accounts = ig.find_instagram_accounts(token, http)
    assert [(a.ig_user_id, a.username, a.page_token) for a in accounts] == [("IG9", "me", "P1")]


def test_bad_credentials_blob_is_refused() -> None:
    with pytest.raises(PublishError, match="reconnect"):
        ig.InstagramCredentials.parse(b'{"ig_user_id": "1"}')
