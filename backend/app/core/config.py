from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="EG_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
        hide_input_in_errors=True,
    )
    env: str = "development"
    allowed_origins: str = (
        "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:8100,http://localhost:8100"
    )
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 13306
    mysql_database: str = "edugraph"
    mysql_user: str = "edugraph"
    mysql_password: SecretStr
    neo4j_uri: str = "bolt://127.0.0.1:17687"
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr
    neo4j_database: str = "neo4j"
    redis_host: str = "127.0.0.1"
    redis_port: int = 16379
    redis_password: SecretStr
    redis_db: int = 0
    redis_namespace: str = "eg:v1"
    redis_default_ttl: int = 300
    # 公共缓存可独立关闭做同口径对照实验；Session 不受该开关影响。
    cache_enabled: bool = True
    cache_namespace: str = Field("eg:v1:cache:c2", pattern=r"^[A-Za-z0-9:_-]{1,100}$")
    cache_mutex_enabled: bool = True
    cache_detail_ttl: int = Field(1800, ge=1)
    cache_graph_ttl: int = Field(300, ge=1)
    cache_options_ttl: int = Field(1800, ge=1)
    cache_scores_ttl: int = Field(600, ge=1)
    cache_negative_ttl: int = Field(45, ge=30, le=60)
    cache_jitter: float = Field(0.2, ge=0, le=0.5)
    cache_lock_ms: int = Field(15000, ge=100)
    cache_wait_seconds: float = Field(1.5, gt=0, le=10)
    cache_load_timeout: float = Field(12, gt=0, le=60)
    cache_redis_timeout: float = Field(0.2, gt=0, le=2)
    cache_breaker_seconds: float = Field(1, gt=0, le=10)
    origin_concurrency: int = Field(8, ge=1, le=50)
    origin_wait_seconds: float = Field(0.5, gt=0, le=5)
    redis_pool_size: int = Field(64, ge=10, le=200)
    # 限流键不含数据版本；修改图谱版本不能意外重置用户窗口。
    rate_limit_enabled: bool = True
    rate_limit_namespace: str = Field("eg:v1:ratelimit", pattern=r"^[A-Za-z0-9:_-]{1,100}$")
    rate_window_seconds: float = Field(60, gt=0, le=3600)
    rate_login_limit: int = Field(60, ge=1, le=10000)
    rate_register_limit: int = Field(30, ge=1, le=10000)
    rate_graph_limit: int = Field(60, ge=1, le=10000)
    rate_public_limit: int = Field(600, ge=1, le=10000)
    rate_ai_limit: int = Field(10, ge=1, le=1000)  # 只预留策略，没有 AI 路由。
    data_version: str = "legacy-20261207-v1"
    db_timeout_seconds: float = 5
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")
    embedding_base_url: str = ""
    embedding_model: str = ""
    embedding_api_key: SecretStr = SecretStr("")
    rerank_base_url: str = ""
    rerank_model: str = ""
    rerank_api_key: SecretStr = SecretStr("")
    provider_timeout_seconds: float = 20
    # 本地模型延迟加载；普通业务启动不下载模型、不占用 GPU。
    rag_device: str = "auto"
    rag_model_cache: Path = PROJECT_ROOT / "data/models"
    rag_embedding_revision: str = ""
    rag_reranker_revision: str = ""
    rag_batch_size: int = Field(8, ge=1, le=32)
    rag_top_k: int = Field(5, ge=1, le=8)
    rag_cache_enabled: bool = True
    rag_cache_namespace: str = Field("eg:v1:rag:c1", pattern=r"^[A-Za-z0-9:_-]{1,100}$")
    rag_embedding_cache_enabled: bool = True
    rag_retrieval_cache_enabled: bool = True
    rag_llm_call_budget: int = Field(200, ge=1, le=1000)
    rag_output_tokens: int = Field(512, ge=64, le=1000)
    rag_assist_router_enabled: bool = False
    rag_search_timeout: float = Field(5, gt=0, le=15)
    rag_vector_timeout: float = Field(8, gt=0, le=20)
    rag_rerank_timeout: float = Field(3, gt=0, le=10)
    rag_breaker_failures: int = Field(3, ge=1, le=20)
    rag_breaker_cooldown: float = Field(20, gt=0, le=300)
    rag_memory_ttl: int = Field(7200, ge=60, le=86400)
    rag_memory_namespace: str = Field("eg:v1:rag-memory", pattern=r"^[A-Za-z0-9:_-]{1,100}$")
    rag_catalog_enabled: bool = True
    rag_catalog_index: Path = PROJECT_ROOT / "data/retrieval/catalog-v8.sqlite3"
    rag_catalog_vectors: Path = PROJECT_ROOT / "data/retrieval/catalog-v8-vectors.npz"
    rag_catalog_vector_enabled: bool = True
    rag_catalog_ranker: Literal["auto", "lexical", "bge", "qwen"] = "auto"
    rag_catalog_qwen_path: Path = PROJECT_ROOT / "data/models/qwen3-reranker-0.6b-e61197e"
    rag_agentic_enabled: bool = True
    rag_agent_max_steps: int = Field(3, ge=1, le=5)
    rag_agent_max_tool_calls: int = Field(6, ge=1, le=12)
    rag_entailment_threshold: float = Field(0.45, ge=0.1, le=0.95)

    @model_validator(mode="after")
    def lock_covers_origin_timeout(self):
        # 回源整体超时必须先于锁租约结束，另留 Redis 往返余量；不依赖无限续租。
        if self.cache_lock_ms <= (self.cache_load_timeout + self.cache_redis_timeout) * 1000:
            raise ValueError("缓存锁租约必须大于回源超时及 Redis 操作余量")
        return self

    @property
    def mysql_url(self) -> URL:
        return URL.create(
            "mysql+asyncmy",
            username=self.mysql_user,
            password=self.mysql_password.get_secret_value(),
            host=self.mysql_host,
            port=self.mysql_port,
            database=self.mysql_database,
            query={"charset": "utf8mb4"},
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
