"""Source allowlist administration: add / update / list / retire (takedown)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from clipforge.domain.values import (
    ClipPolicy,
    Platform,
    SourceStatus,
    WorkspaceId,
    normalise_handle,
)
from clipforge.infra.db import models as m
from clipforge.infra.db.repositories import AuditRepo, SourceRepo

EDITABLE = {
    "clip_policy",
    "policy_url",
    "required_credit_text",
    "notes",
    "channel_id",
    "crop_override",
    "post_tags",
}
_BLANK: dict[str, Any] = {  # a revived (re-added) source starts from these
    "policy_url": None,
    "required_credit_text": "",
    "notes": "",
    "channel_id": None,
    "crop_override": None,
    "post_tags": {},
}
POST_TAG_PLATFORMS = frozenset({"youtube", "instagram", "tiktok"})


def normalise_post_tags(tags: dict[str, str] | None) -> dict[str, str]:
    """{"youtube": "FoltynFamily "} -> {"youtube": "@FoltynFamily"}; blanks dropped."""
    out: dict[str, str] = {}
    for platform, raw in (tags or {}).items():
        if platform not in POST_TAG_PLATFORMS:
            raise ValueError(f"post tags are for {', '.join(sorted(POST_TAG_PLATFORMS))}")
        tag = str(raw).strip()
        if not tag:
            continue
        tag = tag if tag.startswith("@") else f"@{tag}"
        if len(tag) > 60 or any(c.isspace() for c in tag):
            raise ValueError(f"{platform} tag should be one @handle, like @name")
        out[platform] = tag
    return out


class SourceAdmin:
    def __init__(
        self, session: Session, workspace_id: WorkspaceId, actor_user_id: UUID | None = None
    ) -> None:
        self.session = session
        self.workspace_id = workspace_id
        self.actor = actor_user_id
        self.repo = SourceRepo(session, workspace_id)
        self.audit = AuditRepo(session, workspace_id)

    def add(
        self,
        platform: Platform,
        channel_handle: str,
        clip_policy: ClipPolicy = ClipPolicy.UNKNOWN,
        **fields: Any,
    ) -> m.Source:
        handle = normalise_handle(channel_handle)
        old = self.repo.find(platform.value, handle, include_deleted=True)
        if old is not None and old.deleted_at is None:
            raise ValueError(f"source {platform.value}/{handle} already exists")
        bad = set(fields) - EDITABLE
        if bad:
            raise ValueError(f"unknown fields: {sorted(bad)}")
        if "post_tags" in fields:
            fields["post_tags"] = normalise_post_tags(fields["post_tags"])
        if old is not None:
            # Re-adding a deleted channel revives its row (the handle is unique per workspace),
            # so videos that pointed at it link back. Everything is reset to what's given now.
            src = old
            for col, blank in _BLANK.items():
                setattr(src, col, fields.get(col, blank))
            src.clip_policy = clip_policy.value
            src.status, src.retired_at, src.deleted_at = SourceStatus.ACTIVE.value, None, None
            self.session.flush()
        else:
            src = self.repo.add(
                m.Source(
                    workspace_id=self.workspace_id,
                    platform=platform.value,
                    channel_handle=handle,
                    clip_policy=clip_policy.value,
                    status=SourceStatus.ACTIVE.value,
                    **fields,
                )
            )
        # Backfill: videos ingested via override before this channel was allowlisted.
        res = self.session.execute(
            update(m.Video)
            .where(
                m.Video.workspace_id == self.workspace_id,
                m.Video.platform == platform.value,
                m.Video.source_id.is_(None),
                m.Video.channel_handle == handle,
            )
            .values(source_id=src.id)
        )
        self.audit.record(
            "source.added",
            "source",
            src.id,
            self.actor,
            platform=platform.value,
            channel=handle,
            policy=clip_policy.value,
            videos_linked=int(getattr(res, "rowcount", 0) or 0),
            readded=old is not None,
        )
        return src

    def delete(self, source_id: UUID) -> None:
        """Remove a channel from the allowlist (e.g. to re-add it after a mistake). Its videos
        stay but count as unlisted: new ones are refused and nothing can be published until
        it's added again. Clips a takedown hid stay hidden."""
        src = self.repo.get(source_id)
        if src is None:
            raise LookupError("source not found")
        src.deleted_at = datetime.now(UTC)
        self.session.flush()
        self.audit.record(
            "source.deleted",
            "source",
            src.id,
            self.actor,
            platform=src.platform,
            channel=src.channel_handle,
            was_status=src.status,
        )

    def update(self, source_id: UUID, **fields: Any) -> m.Source:
        src = self.repo.get(source_id)
        if src is None:
            raise LookupError("source not found")
        bad = set(fields) - EDITABLE
        if bad:
            raise ValueError(f"unknown fields: {sorted(bad)}")
        if "clip_policy" in fields:
            fields["clip_policy"] = ClipPolicy(fields["clip_policy"]).value
        if "post_tags" in fields:
            fields["post_tags"] = normalise_post_tags(fields["post_tags"])
        changes = {k: v for k, v in fields.items() if getattr(src, k) != v}
        for k, v in changes.items():
            setattr(src, k, v)
        self.session.flush()
        if changes:
            self.audit.record(
                "source.updated", "source", src.id, self.actor, changed=sorted(changes)
            )
        return src

    def list(self, limit: int = 100, offset: int = 0) -> Sequence[m.Source]:
        return self.repo.list(limit=limit, offset=offset)

    def retire(self, source_id: UUID, reason: str = "") -> int:
        """Takedown: block the source and hide every clip cut from its videos.
        Returns the number of clips hidden."""
        src = self.repo.get(source_id)
        if src is None:
            raise LookupError("source not found")
        now = datetime.now(UTC)
        src.status, src.retired_at = SourceStatus.RETIRED.value, now

        # Match by source_id AND by channel, so videos ingested via override are covered too.
        channel_match = [m.Video.channel_handle == src.channel_handle]
        if src.channel_id:
            channel_match.append(m.Video.channel_id == src.channel_id)
        video_filter = (
            m.Video.workspace_id == self.workspace_id,
            or_(
                m.Video.source_id == src.id,
                and_(m.Video.platform == src.platform, or_(*channel_match)),
            ),
        )
        self.session.execute(update(m.Video).where(*video_filter).values(status="source_retired"))
        video_ids = select(m.Video.id).where(*video_filter)
        cand_ids = select(m.Candidate.id).where(
            m.Candidate.workspace_id == self.workspace_id, m.Candidate.video_id.in_(video_ids)
        )
        res = self.session.execute(
            update(m.Clip)
            .where(
                m.Clip.workspace_id == self.workspace_id,
                m.Clip.candidate_id.in_(cand_ids),
                m.Clip.deleted_at.is_(None),
            )
            .values(deleted_at=now)
        )
        hidden = int(getattr(res, "rowcount", 0) or 0)
        self.session.flush()
        self.audit.record(
            "source.retired", "source", src.id, self.actor, reason=reason, clips_hidden=hidden
        )
        return hidden
