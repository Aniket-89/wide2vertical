"""listicle compilations: a candidate can have several parts and a theme

Revision ID: 8c3d4e5f6a71
Revises: 5b7e1c2a9f40
Create Date: 2026-12-02 15:00:00

Owner approved this data-model change on 2026-12-02 (ADR-0045). The one-window-per-span
uniqueness now applies to single moments only; compilations are unique per theme instead.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "8c3d4e5f6a71"
down_revision: str | None = "5b7e1c2a9f40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "candidates", sa.Column("segments", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column("candidates", sa.Column("theme", sa.String(length=40), nullable=True))
    op.drop_constraint("uq_candidates_video_id", "candidates", type_="unique")
    op.create_index(
        "uq_candidates_single_window",
        "candidates",
        ["video_id", "scoring_profile_id", "start_s", "end_s"],
        unique=True,
        postgresql_where=sa.text("segments IS NULL"),
    )
    op.create_index(
        "uq_candidates_theme",
        "candidates",
        ["video_id", "scoring_profile_id", "theme"],
        unique=True,
        postgresql_where=sa.text("theme IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM candidates WHERE segments IS NOT NULL AND id NOT IN (SELECT candidate_id FROM clips)"
    )
    op.drop_index("uq_candidates_theme", table_name="candidates")
    op.drop_index("uq_candidates_single_window", table_name="candidates")
    op.create_unique_constraint(
        "uq_candidates_video_id",
        "candidates",
        ["video_id", "scoring_profile_id", "start_s", "end_s"],
    )
    op.drop_column("candidates", "theme")
    op.drop_column("candidates", "segments")
