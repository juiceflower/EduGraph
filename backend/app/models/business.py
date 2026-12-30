from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.mysql import BIGINT, DATETIME, JSON, MEDIUMTEXT, TEXT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    # MySQL has no INSERT RETURNING. Fetch server timestamps/defaults during
    # async flush, so attribute access never triggers implicit blocking I/O.
    __mapper_args__ = {"eager_defaults": True}


class Created:
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), server_default=text("(UTC_TIMESTAMP(6))"))


class Updated(Created):
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6),
        server_default=text("(UTC_TIMESTAMP(6))"),
        onupdate=text("UTC_TIMESTAMP(6)"),
    )


class AppUser(Updated, Base):
    __tablename__ = "app_user"
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    email: Mapped[str | None] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    __table_args__ = (
        UniqueConstraint("username", name="uq_user_username"),
        UniqueConstraint("email", name="uq_user_email"),
        CheckConstraint("status IN ('active','disabled')", name="ck_user_status"),
    )


class Favorite(Created, Base):
    __tablename__ = "favorite"
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT(unsigned=True), ForeignKey("app_user.id"), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    display_name_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    data_version: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (
        UniqueConstraint("user_id", "entity_id", name="uq_favorite_user_entity"),
        Index("ix_favorite_user_created", "user_id", "created_at", "id"),
    )


class SearchHistory(Created, Base):
    __tablename__ = "search_history"
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT(unsigned=True), ForeignKey("app_user.id"), nullable=False)
    query_text: Mapped[str] = mapped_column(TEXT, nullable=False)
    route: Mapped[str] = mapped_column(String(32), nullable=False)
    filters_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    entity_ids: Mapped[list[str] | None] = mapped_column(JSON)
    data_version: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (Index("ix_history_user_created", "user_id", "created_at", "id"),)


class AIConversation(Updated, Base):
    __tablename__ = "ai_conversation"
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT(unsigned=True), ForeignKey("app_user.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(16), server_default="open")
    __table_args__ = (
        Index("ix_conversation_user_updated", "user_id", "updated_at", "id"),
        CheckConstraint("status IN ('open','archived')", name="ck_conversation_status"),
    )


class AIMessage(Created, Base):
    __tablename__ = "ai_message"
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("ai_conversation.id"),
        nullable=False,
    )
    seq: Mapped[int] = mapped_column(nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="queued")
    parent_message_id: Mapped[int | None] = mapped_column(BIGINT(unsigned=True))
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str | None] = mapped_column(String(120))
    data_version: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_snapshot: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    retrieval_trace: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    usage_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    completed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    __table_args__ = (
        UniqueConstraint("conversation_id", "seq", name="uq_message_conversation_seq"),
        UniqueConstraint("conversation_id", "request_id", "role", name="uq_message_request_role"),
        UniqueConstraint("id", "conversation_id", name="uq_message_id_conversation"),
        ForeignKeyConstraint(
            ["parent_message_id", "conversation_id"],
            ["ai_message.id", "ai_message.conversation_id"],
            name="fk_message_parent_same_conversation",
        ),
        Index("ix_message_conversation_created", "conversation_id", "created_at", "id"),
        CheckConstraint("seq > 0 AND CHAR_LENGTH(request_id) > 0", name="ck_message_sequence_request"),
        CheckConstraint("role IN ('user','assistant','system')", name="ck_message_role"),
        CheckConstraint(
            "status IN ('queued','running','completed','failed','cancelled')", name="ck_message_status"
        ),
    )


class UserFeedback(Created, Base):
    __tablename__ = "user_feedback"
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT(unsigned=True), ForeignKey("app_user.id"), nullable=False)
    message_id: Mapped[int | None] = mapped_column(BIGINT(unsigned=True), ForeignKey("ai_message.id"))
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(64))
    rating: Mapped[int | None] = mapped_column()
    reason: Mapped[str | None] = mapped_column(String(64))
    comment: Mapped[str | None] = mapped_column(TEXT)
    __table_args__ = (
        Index("ix_feedback_user_created", "user_id", "created_at", "id"),
        Index("ix_feedback_message", "message_id"),
        CheckConstraint("rating IS NULL OR rating IN (-1,1)", name="ck_feedback_rating"),
    )


class UserMemoryFact(Updated, Base):
    """工业级双层记忆的冷路径持久化事实表（借鉴 Mem0 原子事实 + Zep/Graphiti 双时态软失效）。"""

    __tablename__ = "user_memory_fact"
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT(unsigned=True), ForeignKey("app_user.id"), nullable=False)
    fact_key: Mapped[str] = mapped_column(String(48), nullable=False)
    fact_value: Mapped[str] = mapped_column(String(255), nullable=False)
    display_label: Mapped[str] = mapped_column(String(64), nullable=False)
    source_query: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="active")
    superseded_by_id: Mapped[int | None] = mapped_column(BIGINT(unsigned=True))
    superseded_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    __table_args__ = (
        Index("ix_memory_user_status_key", "user_id", "status", "fact_key"),
        CheckConstraint("status IN ('active','superseded','deleted')", name="ck_memory_fact_status"),
    )
