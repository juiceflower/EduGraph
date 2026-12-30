"""Read-only contextual passage search over an independently built catalogue snapshot."""

import re
import sqlite3
import time
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

SCHEMA = "catalog-passages-v2"
_TOKEN_RUNS = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def index_tokens(text: str) -> list[str]:
    tokens = []
    for run in _TOKEN_RUNS.findall(normalize(text)):
        if run.isascii() or len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i:i + 2] for i in range(len(run) - 1))
    return tokens


@dataclass(frozen=True)
class CatalogScope:
    schools: tuple[str, ...] = ()
    province: str = ""
    degree: str = ""
    honors: tuple[str, ...] = ()


_BIND_FILTER = """
    (? = '' OR s.province = ?) AND (? = '' OR o.degree = ?)
"""


def _scope_sql(scope: CatalogScope) -> tuple[str, list[str]]:
    sql = _BIND_FILTER
    args = [scope.province, scope.province, scope.degree, scope.degree]
    if scope.schools:
        sql += f" AND o.school_id IN ({','.join('?' for _ in scope.schools)})"
        args.extend(scope.schools)
    for honor in scope.honors:
        sql += " AND instr(s.honors, ?) > 0"
        args.append(f"|{honor}|")
    return sql, args


class CatalogIndex:
    def __init__(self, path: Path):
        self.path = path
        self._fingerprint: tuple[int, int] | None = None
        self._revision: str | None = None

    def _connection(self, seconds: float = 2):
        connection = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=seconds)
        connection.row_factory = sqlite3.Row
        deadline = time.monotonic() + seconds
        connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 4000)
        return connection

    def revision(self) -> str | None:
        try:
            stat = self.path.stat()
            fingerprint = (stat.st_mtime_ns, stat.st_size)
            if fingerprint != self._fingerprint:
                with closing(self._connection()) as conn:
                    meta = dict(conn.execute("SELECT key, value FROM metadata"))
                self._revision = meta["revision"] if meta["schema"] == SCHEMA else None
                self._fingerprint = fingerprint
            return self._revision
        except (KeyError, OSError, sqlite3.Error):
            return None

    def resolve(self, query: str, explicit_id: str) -> tuple[list[dict], list[str]]:
        try:
            with closing(self._connection()) as conn:
                schools = conn.execute(
                    "SELECT id,title,province FROM school WHERE ('' != ? AND id=?) OR instr(?,title)>0 "
                    "ORDER BY length(title) DESC,id LIMIT 12",
                    (explicit_id, explicit_id, query),
                ).fetchall()
                provinces = conn.execute("SELECT DISTINCT province FROM school WHERE province!=''").fetchall()
            return [dict(row) for row in schools], [row[0] for row in provinces]
        except sqlite3.Error as exc:
            raise RuntimeError("catalogue scope unavailable") from exc

    def search(self, query: str, scope: CatalogScope, limit: int, field: str = "") -> list[dict]:
        tokens = list(dict.fromkeys(token for token in index_tokens(query) if len(token) > 1))[:48]
        if not tokens:
            return []
        match = " OR ".join(f'"{token}"' for token in tokens)
        predicate, params = _scope_sql(scope)
        try:
            with closing(self._connection()) as conn:
                rows = conn.execute(
                    "SELECT p.id, p.document_id, p.start, p.end, p.text, d.field, d.shared_schools, d.heading, "
                    "       d.heading_context, bm25(passage_search, 1.0, 0.35) AS score "
                    "FROM passage_search JOIN passage p ON p.id=passage_search.rowid "
                    "JOIN document d ON d.id=p.document_id "
                    "WHERE passage_search MATCH ? AND (? = '' OR d.field = ?) AND EXISTS ("
                    "SELECT 1 FROM binding b JOIN offering o ON o.id=b.offering_id "
                    "JOIN school s ON s.id=o.school_id WHERE b.document_id=d.id AND " + predicate + ") "
                    "ORDER BY score, p.id LIMIT ?",
                    [match, field, field, *params, limit],
                ).fetchall()
                return [dict(row) for row in rows]
        except sqlite3.Error as exc:
            raise RuntimeError("catalogue search unavailable") from exc

    def bindings(self, document_ids: list[str], scope: CatalogScope, limit_per_document: int = 4) -> dict:
        if not document_ids:
            return {}
        predicate, params = _scope_sql(scope)
        placeholders = ",".join("?" for _ in document_ids)
        try:
            with closing(self._connection()) as conn:
                rows = conn.execute(
                    "WITH ranked AS (SELECT b.document_id, b.school_attributed, o.id AS offering_id, "
                    "o.title, o.degree, o.source_record, s.id AS school_id, s.title AS school, s.province, "
                    "s.source_record AS school_source, o.edge_provenance, "
                    "ROW_NUMBER() OVER (PARTITION BY b.document_id ORDER BY s.title, o.title, o.id) AS position "
                    "FROM binding b JOIN offering o ON o.id=b.offering_id JOIN school s ON s.id=o.school_id "
                    f"WHERE b.document_id IN ({placeholders}) AND " + predicate + ") "
                    "SELECT * FROM ranked WHERE position <= ? ORDER BY document_id, position",
                    [*document_ids, *params, limit_per_document],
                ).fetchall()
            result: dict[str, list[dict]] = {}
            for row in rows:
                result.setdefault(row["document_id"], []).append(dict(row))
            return result
        except sqlite3.Error as exc:
            raise RuntimeError("catalogue provenance unavailable") from exc

    def siblings(self, document_ids: list[str], per_document: int = 10) -> list[dict]:
        if not document_ids:
            return []
        placeholders = ",".join("?" for _ in document_ids)
        try:
            with closing(self._connection()) as conn:
                rows = conn.execute(
                    "WITH sibling AS (SELECT p.id, p.document_id, p.start, p.end, p.text, "
                    "d.field, d.shared_schools, d.heading, d.heading_context, "
                    "ROW_NUMBER() OVER (PARTITION BY p.document_id ORDER BY p.start, p.id) AS position "
                    "FROM passage p JOIN document d ON d.id=p.document_id "
                    f"WHERE p.document_id IN ({placeholders})) "
                    "SELECT * FROM sibling WHERE position<=? ORDER BY document_id, position",
                    [*document_ids, per_document],
                ).fetchall()
            return [dict(row) for row in rows]
        except sqlite3.Error as exc:
            raise RuntimeError("catalogue parent passage expansion unavailable") from exc

    def scoped_passage_ids(self, scope: CatalogScope, field: str = "") -> list[int]:
        predicate, params = _scope_sql(scope)
        try:
            with closing(self._connection()) as conn:
                rows = conn.execute(
                    "SELECT p.id FROM passage p JOIN document d ON d.id = p.document_id "
                    "WHERE (? = '' OR d.field = ?) AND EXISTS ("
                    "SELECT 1 FROM binding b JOIN offering o ON o.id = b.offering_id "
                    "JOIN school s ON s.id = o.school_id WHERE b.document_id = d.id AND "
                    + predicate
                    + ") ORDER BY p.id",
                    [field, field, *params],
                ).fetchall()
            return [int(row[0]) for row in rows]
        except sqlite3.Error as exc:
            raise RuntimeError("catalogue scope passage lookup unavailable") from exc

    def passages_by_ids(self, passage_ids: list[int]) -> list[dict]:
        if not passage_ids:
            return []
        placeholders = ",".join("?" for _ in passage_ids)
        try:
            with closing(self._connection()) as conn:
                rows = conn.execute(
                    "SELECT p.id, p.document_id, p.start, p.end, p.text, d.field, d.shared_schools, "
                    "       d.heading, d.heading_context "
                    "FROM passage p JOIN document d ON d.id = p.document_id "
                    f"WHERE p.id IN ({placeholders})",
                    passage_ids,
                ).fetchall()
            return [dict(row) for row in rows]
        except sqlite3.Error as exc:
            raise RuntimeError("catalogue passage fetch unavailable") from exc

    def shared_offering_text(self, entity_id: str, field: str, text: str) -> int:
        """Classify an older index excerpt only when it matches the newer source body."""
        normalized_excerpt = re.sub(r"\s+", "", normalize(text))
        try:
            with closing(self._connection()) as conn:
                rows = conn.execute(
                    "SELECT d.body,d.shared_schools,o.title FROM binding b JOIN document d ON d.id=b.document_id "
                    "JOIN offering o ON o.id=b.offering_id WHERE b.offering_id=? AND d.field=? AND d.shared_schools>1",
                    (entity_id, field),
                )
                for row in rows:
                    title_prefix = re.sub(r"\s+", "", normalize(row["title"] + "："))
                    excerpt = normalized_excerpt.removeprefix(title_prefix)
                    if len(excerpt) >= 20 and excerpt in re.sub(r"\s+", "", normalize(row["body"])):
                        return row["shared_schools"]
        except sqlite3.Error as exc:
            raise RuntimeError("catalogue provenance unavailable") from exc
        return 0
