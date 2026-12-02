"""shared post title per video, per-platform post tags per source

Revision ID: 5b7e1c2a9f40
Revises: d602c1b21390
Create Date: 2026-12-02 12:30:00

Owner approved this data-model change on 2026-12-02 (ADR-0041).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "5b7e1c2a9f40"
down_revision: str | None = "d602c1b21390"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("videos", sa.Column("post_title", sa.Text(), server_default="", nullable=False))
    op.add_column(
        "sources",
        sa.Column(
            "post_tags",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("sources", "post_tags")
    op.drop_column("videos", "post_title")
