"""Validated public REST response contracts; raw graph properties remain extensible."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Envelope[T](BaseModel):
    code: str
    data: T
    request_id: str


class EntityOutput(BaseModel):
    model_config = ConfigDict(extra="allow")
    entity_id: str
    name: str
    type: str


class PageOutput[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None
    coverage: str | None = None
    total_count: int | None = None


class ItemsOutput[T](BaseModel):
    items: list[T]
    coverage: str | None = None
    notice: str | None = None


class UserOutput(BaseModel):
    id: str
    username: str
    email: str | None


class OptionsOutput(BaseModel):
    regions: list[EntityOutput]
    honors: list[str]


class EdgeOutput(BaseModel):
    source: str
    target: str
    type: str
    provenance: str | None


class GraphOutput(BaseModel):
    nodes: list[EntityOutput] = Field(max_length=100)
    edges: list[EdgeOutput] = Field(max_length=150)
    limited: bool
    max_depth: int


class ScoreOutput(BaseModel):
    model_config = ConfigDict(extra="allow")
    record_id: str
    university_id: str
    province_id: str
    year: int
    category: str
    batch: str
    enrollment_type: str
    score: int | None
    rank: int | None
    low_score_raw: str
    parse_status: str


class HistoryOutput(BaseModel):
    id: str
    query_text: str
    route: str
    filters: dict[str, Any] | None
    created_at: str
