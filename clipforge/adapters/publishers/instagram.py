"""Instagram Reels publisher: Instagram API with Facebook Login (graph.facebook.com).

Owner decision 2026-12-01 (ADR-0040): the Facebook-Login variant, because it is the only one
Meta documents for uploading a *local* file (resumable upload via rupload.facebook.com). The
Instagram-Login variant needs the video at a public URL, which a local install doesn't have.

Flow: create a REELS container (upload_type=resumable) -> POST the bytes to rupload -> poll the
container until FINISHED -> media_publish -> read the permalink.

Credentials (sealed in publish_targets.secret_ref) are JSON:
``{"ig_user_id", "username", "page_token", "user_token", "user_token_expires_at"}``. The Page
token, derived from a long-lived user token, has no expiry (Meta's access-token guide), so
posting keeps working; the user token (60 days) is only a fallback for insights.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import httpx

from clipforge.ports.publish import PublishError, PublishRequest, PublishResult, VideoStats

GRAPH_VERSION = "v27.0"
GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"
CAPTION_MAX = 2200
MAX_BYTES = 300 * 1024 * 1024  # Reels limit
SCOPES = (
    "instagram_basic",
    "instagram_content_publish",
    "instagram_manage_insights",
    "pages_show_list",
    "pages_read_engagement",
)
RETRYABLE = {500, 502, 503, 504}


def _meta_error(resp: httpx.Response) -> str:
    """Meta's error message/code, never the request (the token is in its headers)."""
    try:
        body = resp.json()
    except ValueError:
        return f"HTTP {resp.status_code}"
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        code = err.get("code", "")
        sub = err.get("error_subcode", "")
        msg = str(err.get("error_user_msg") or err.get("message") or "")[:300]
        return f"HTTP {resp.status_code} code={code}{f'/{sub}' if sub else ''} {msg}".strip()
    debug = body.get("debug_info") if isinstance(body, dict) else None  # rupload style
    if isinstance(debug, dict):
        return f"HTTP {resp.status_code} {str(debug.get('message', ''))[:300]}".strip()
    return f"HTTP {resp.status_code}"


def build_caption(title: str, description: str) -> str:
    """Title, blank line, description; trimmed to Instagram's limit without cutting the last
    paragraph (that's where the source's required credit sits)."""
    title, description = title.strip(), description.strip()
    text = f"{title}\n\n{description}" if description else title
    if len(text) <= CAPTION_MAX:
        return text
    body, sep, tail = description.rpartition("\n\n")
    if not sep:
        body, tail = description, ""
    keep = CAPTION_MAX - len(title) - len(tail) - 6
    trimmed = body[: max(0, keep)].rstrip()
    parts = [p for p in (title, trimmed + ("…" if trimmed else ""), tail) if p]
    return "\n\n".join(parts)[:CAPTION_MAX]


@dataclass(frozen=True)
class InstagramCredentials:
    ig_user_id: str
    username: str
    page_token: str
    user_token: str = ""
    user_token_expires_at: str = ""  # ISO; informational

    @classmethod
    def parse(cls, raw: bytes) -> InstagramCredentials:
        try:
            d = json.loads(raw)
            return cls(
                str(d["ig_user_id"]),
                str(d.get("username", "")),
                str(d["page_token"]),
                str(d.get("user_token", "")),
                str(d.get("user_token_expires_at", "")),
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise PublishError("stored Instagram credentials are incomplete; reconnect") from exc

    def dumps(self) -> bytes:
        return json.dumps(self.__dict__).encode()


class InstagramPublisher:
    platform: ClassVar[str] = "instagram"

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        poll_every_s: float = 15.0,
        max_wait_s: float = 900.0,
        upload_retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.http = client or httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))
        self.poll_every_s = poll_every_s
        self.max_wait_s = max_wait_s
        self.upload_retries = upload_retries
        self.sleep = sleep
        self.clock = clock

    @staticmethod
    def _auth(token: str) -> dict[str, str]:
        return {"Authorization": f"OAuth {token}"}

    # ------------------------------------------------------------ publish
    def publish(self, req: PublishRequest, credentials: bytes) -> PublishResult:
        creds = InstagramCredentials.parse(credentials)
        size = req.path.stat().st_size
        if size > MAX_BYTES:
            raise PublishError("the video is over Instagram's 300 MB Reels limit")
        auth = self._auth(creds.page_token)

        start = self.http.post(
            f"{GRAPH}/{creds.ig_user_id}/media",
            headers=auth,
            data={
                "media_type": "REELS",
                "upload_type": "resumable",
                "caption": build_caption(req.title, req.description),
            },
        )
        if start.status_code != 200:
            raise PublishError(f"Instagram refused the post: {_meta_error(start)}")
        body = start.json()
        container, upload_uri = str(body.get("id", "")), str(body.get("uri", ""))
        if not container or not upload_uri.startswith("https://rupload.facebook.com/"):
            raise PublishError("Instagram didn't return an upload address")

        self._upload(upload_uri, req, size, auth)
        self._wait_until_ready(container, auth)

        done = self.http.post(
            f"{GRAPH}/{creds.ig_user_id}/media_publish",
            headers=auth,
            data={"creation_id": container},
        )
        if done.status_code != 200:
            raise PublishError(f"Instagram publishing failed: {_meta_error(done)}")
        media_id = str(done.json().get("id", ""))
        if not media_id:
            raise PublishError("Instagram published but returned no media id")
        return PublishResult(media_id, self._permalink(media_id, auth))

    def _upload(self, uri: str, req: PublishRequest, size: int, auth: dict[str, str]) -> None:
        data = req.path.read_bytes()  # <= 300 MB, checked above
        last = ""
        for attempt in range(self.upload_retries):
            try:
                resp = self.http.post(
                    uri,
                    headers={**auth, "offset": "0", "file_size": str(size)},
                    content=data,
                )
            except httpx.TransportError as exc:
                last = type(exc).__name__
            else:
                if resp.status_code == 200 and resp.json().get("success") is True:
                    return
                last = _meta_error(resp)
                if resp.status_code not in RETRYABLE:
                    break
            self.sleep(min(30.0, 2.0 * 2**attempt))
        raise PublishError(f"Instagram upload failed: {last}")

    def _wait_until_ready(self, container: str, auth: dict[str, str]) -> None:
        deadline = self.clock() + self.max_wait_s
        while True:
            try:
                resp = self.http.get(
                    f"{GRAPH}/{container}", headers=auth, params={"fields": "status_code,status"}
                )
            except httpx.TransportError:
                resp = None
            if resp is not None and resp.status_code == 200:
                d = resp.json()
                code = d.get("status_code")
                if code in ("FINISHED", "PUBLISHED"):
                    return
                if code in ("ERROR", "EXPIRED"):
                    raise PublishError(
                        f"Instagram couldn't process the video: {d.get('status', code)}"
                    )
            elif resp is not None and resp.status_code not in RETRYABLE:
                raise PublishError(f"Instagram status check failed: {_meta_error(resp)}")
            if self.clock() >= deadline:
                raise PublishError("Instagram is still processing the video; try again later")
            self.sleep(self.poll_every_s)

    def _permalink(self, media_id: str, auth: dict[str, str]) -> str:
        try:
            resp = self.http.get(
                f"{GRAPH}/{media_id}", headers=auth, params={"fields": "permalink"}
            )
            if resp.status_code == 200 and resp.json().get("permalink"):
                return str(resp.json()["permalink"])
        except httpx.TransportError:
            pass
        return "https://www.instagram.com/"  # posted fine; the link just couldn't be read

    # ------------------------------------------------------------ stats
    def stats(self, external_ids: Sequence[str], credentials: bytes) -> dict[str, VideoStats]:
        creds = InstagramCredentials.parse(credentials)
        # Meta's docs disagree on which token insights take; try the Page token, then the user one
        tokens = [t for t in (creds.page_token, creds.user_token) if t]
        out: dict[str, VideoStats] = {}
        for mid in dict.fromkeys(external_ids):
            for token in tokens:
                got = self._one(mid, self._auth(token))
                if got is None:
                    continue
                stats, has_insights = got
                out.setdefault(mid, stats)  # likes/comments even if no token reads insights
                if has_insights:
                    out[mid] = stats
                    break
        return out

    def _one(self, media_id: str, auth: dict[str, str]) -> tuple[VideoStats, bool] | None:
        """(stats, whether insights were readable with this token), or None if the media
        itself couldn't be read."""
        base = self.http.get(
            f"{GRAPH}/{media_id}", headers=auth, params={"fields": "like_count,comments_count"}
        )
        if base.status_code != 200:
            return None
        b = base.json()
        metrics: dict[str, int] = {}
        has_insights = False
        for names in ("views,reach,shares,saved", "reach,shares,saved"):  # "views" is new
            ins = self.http.get(
                f"{GRAPH}/{media_id}/insights", headers=auth, params={"metric": names}
            )
            if ins.status_code == 200:
                has_insights = True
                for row in ins.json().get("data", []):
                    vals = row.get("values") or [{}]
                    v = vals[0].get("value")
                    if isinstance(v, int):
                        metrics[str(row.get("name"))] = v
                break
        likes, comments = b.get("like_count"), b.get("comments_count")
        stats = VideoStats(
            views=metrics.get("views", 0),
            likes=likes if isinstance(likes, int) else None,
            comments=comments if isinstance(comments, int) else None,
            extra={k: v for k, v in metrics.items() if k != "views"},
        )
        return stats, has_insights


# ---------------------------------------------------------------- one-time connect (CLI)
@dataclass(frozen=True)
class InstagramAccount:
    page_name: str
    ig_user_id: str
    username: str
    page_token: str


def exchange_long_lived(
    app_id: str, app_secret: str, short_token: str, http: httpx.Client | None = None
) -> tuple[str, datetime]:
    """Short-lived user token (Graph API Explorer) -> long-lived user token (~60 days)."""
    client = http or httpx.Client(timeout=30)
    resp = client.get(
        f"{GRAPH}/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": app_id,
            "client_secret": app_secret,
            "fb_exchange_token": short_token,
        },
    )
    if resp.status_code != 200:
        raise PublishError(f"token exchange failed: {_meta_error(resp)}")
    d = resp.json()
    expires = datetime.now(UTC) + timedelta(seconds=int(d.get("expires_in") or 60 * 86400))
    return str(d["access_token"]), expires


def find_instagram_accounts(
    user_token: str, http: httpx.Client | None = None
) -> list[InstagramAccount]:
    """Pages the user manages that have an Instagram professional account linked. Page tokens
    fetched with a long-lived user token don't expire."""
    client = http or httpx.Client(timeout=30)
    resp = client.get(
        f"{GRAPH}/me/accounts",
        headers={"Authorization": f"OAuth {user_token}"},
        params={"fields": "name,access_token,instagram_business_account{id,username}"},
    )
    if resp.status_code != 200:
        raise PublishError(f"couldn't list your Facebook Pages: {_meta_error(resp)}")
    out = []
    for page in resp.json().get("data", []):
        ig = page.get("instagram_business_account") or {}
        if ig.get("id") and page.get("access_token"):
            out.append(
                InstagramAccount(
                    str(page.get("name", "")),
                    str(ig["id"]),
                    str(ig.get("username", "")),
                    str(page["access_token"]),
                )
            )
    return out
