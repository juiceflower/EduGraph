"""add_user_memory_fact

Revision ID: c2a9f7d13b08
Revises: 84d3e519e2ae
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "c2a9f7d13b08"
down_revision: str | None = "84d3e519e2ae"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_memory_fact",
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, nullable=False),
        sa.Column("user_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("fact_key", sa.String(length=48), nullable=False),
        sa.Column("fact_value", sa.String(length=255), nullable=False),
        sa.Column("display_label", sa.String(length=64), nullable=False),
        sa.Column("source_query", sa.String(length=300), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("superseded_by_id", mysql.BIGINT(unsigned=True), nullable=True),
        sa.Column("superseded_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("updated_at", mysql.DATETIME(fsp=6), server_default=sa.text("(UTC_TIMESTAMP(6))"), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), server_default=sa.text("(UTC_TIMESTAMP(6))"), nullable=False),
        sa.CheckConstraint("status IN ('active','superseded','deleted')", name="ck_memory_fact_status"),
        sa.ForeignKeyConstraint(["user_id"], ["app_user.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_memory_user_status_key", "user_memory_fact", ["user_id", "status", "fact_key"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_memory_user_status_key", table_name="user_memory_fact")
    op.drop_table("user_memory_fact")
