# ruff: noqa: E402
"""Build a versioned contextual catalogue index and publish it atomically."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import uuid
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.rag.catalog_index import SCHEMA, index_tokens, normalize

DDL = """
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE school(id TEXT PRIMARY KEY, title TEXT NOT NULL, province TEXT NOT NULL,
                    source_record TEXT NOT NULL, honors TEXT NOT NULL);
CREATE TABLE offering(id TEXT PRIMARY KEY, title TEXT NOT NULL, school_id TEXT NOT NULL,
                      degree TEXT NOT NULL, source_record TEXT NOT NULL, edge_provenance TEXT NOT NULL);
CREATE TABLE document(id TEXT PRIMARY KEY, field TEXT NOT NULL, body TEXT NOT NULL,
                      shared_schools INTEGER NOT NULL, heading TEXT NOT NULL, heading_context TEXT NOT NULL);
CREATE TABLE binding(document_id TEXT NOT NULL, offering_id TEXT NOT NULL, school_attributed INTEGER NOT NULL,
                     PRIMARY KEY(document_id, offering_id));
CREATE TABLE passage(id INTEGER PRIMARY KEY, document_id TEXT NOT NULL,
                     start INTEGER NOT NULL, end INTEGER NOT NULL, text TEXT NOT NULL);
CREATE VIRTUAL TABLE passage_search USING fts5(body, context, content='', tokenize='unicode61');
CREATE INDEX binding_by_offering ON binding(offering_id, document_id);
"""


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_rows(path, checksum):
    with path.open("rb") as source:
        for line in source:
            checksum.update(line)
            if line.strip():
                yield json.loads(line)


def passage_offsets(text: str, target: int = 235, maximum: int = 360):
    """Retain contiguous original offsets; prefer sentence and clause boundaries."""
    boundaries = [match.end() for match in re.finditer(r"[。！？!；;]", text)]
    start = 0
    while start < len(text):
        hard_end = min(start + maximum, len(text))
        if hard_end == len(text):
            end = hard_end
        else:
            stable = [i for i in boundaries if start + 90 <= i <= hard_end]
            end = min(stable, key=lambda i: abs(i - start - target)) if stable else hard_end
            if not stable:
                clause = max(text.rfind(",", start + 90, hard_end), text.rfind("，", start + 90, hard_end))
                if clause >= 0:
                    end = clause + 1
        first = start + len(text[start:end]) - len(text[start:end].lstrip())
        last = start + len(text[start:end].rstrip())
        if last - first >= 12:
            yield first, last
        start = end


def build(source: Path, output: Path):
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    native_version = manifest["data_version"]
    checksum = hashlib.sha256(SCHEMA.encode())
    schools, offerings, owners = {}, {}, defaultdict(dict)
    for row in read_rows(source / "entities.jsonl", checksum):
        if not str(row.get("source_record_id") or "").startswith(native_version + ":"):
            continue
        if row["type"] == "University":
            schools[row["entity_id"]] = row
        elif row["type"] == "MajorOffering":
            offerings[row["entity_id"]] = row
    for row in read_rows(source / "relationships.jsonl", checksum):
        if row["kind"] == "OFFERS" and row["source"] in schools and row["target"] in offerings:
            if row.get("data_version") == native_version and row.get("provenance"):
                owners[row["target"]][row["source"]] = row["provenance"]

    documents, valid_offerings, families = {}, {}, defaultdict(set)
    fields = Counter()
    for identifier, row in offerings.items():
        match = owners.get(identifier, {})
        school_id = row.get("university_id")
        if set(match) != {school_id}:
            continue
        school = schools[school_id]
        degree = row.get("degree") or ""
        degree = "专科" if "专科" in degree or "高职" in degree else degree
        valid_offerings[identifier] = (identifier, row["name"], school_id, degree, row["source_record_id"], match[school_id])
        for field in ("description", "career_info"):
            body = row.get(field) or ""
            if len(body.strip()) < 30:
                continue
            key = digest(f"{field}\0{body}")
            family = digest(f"{field}\0{re.sub(r'\s+', '', normalize(body))}")
            families[family].add(school_id)
            document = documents.setdefault(key, {"body": body, "field": field, "family": family, "titles": set(), "bindings": []})
            document["titles"].add(row["name"])
            attributed = school["name"] in body or bool(re.search(r"(?:本校|我校|我院)(?:的|在|设|开|建|实|与|、|共|具有)", body))
            document["bindings"].append((identifier, int(attributed)))
            fields[field] += 1
    if not valid_offerings or not documents:
        raise ValueError("The snapshot has no verifiable offering documents")

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{uuid.uuid4().hex}.tmp")
    revision = checksum.hexdigest()
    report = Counter(fields)
    try:
        with closing(sqlite3.connect(temporary)) as conn:
            conn.executescript(DDL)
            conn.executemany(
                "INSERT INTO school VALUES (?,?,?,?,?)",
                [(sid, row["name"], row.get("province_name") or "", row["source_record_id"],
                  "|" + "|".join(row.get("honor_tags", [])) + "|") for sid, row in schools.items()],
            )
            conn.executemany("INSERT INTO offering VALUES (?,?,?,?,?,?)", valid_offerings.values())
            passage_id = 0
            for key, doc in documents.items():
                label = "专业课程与培养" if doc["field"] == "description" else "专业就业与岗位方向"
                heading = " / ".join(sorted(doc["titles"])[:8])
                shared_schools = len(families[doc["family"]])
                attributed = any(row[1] for row in doc["bindings"]) and shared_schools == 1
                context = f"{label}　{heading}"
                if attributed:
                    context += "　" + schools[valid_offerings[doc["bindings"][0][0]][2]]["name"]
                conn.execute("INSERT INTO document VALUES (?,?,?,?,?,?)", (key, doc["field"], doc["body"], shared_schools, heading, context))
                conn.executemany("INSERT INTO binding VALUES (?,?,?)", [(key, uid, owns and shared_schools == 1) for uid, owns in doc["bindings"]])
                report["shared_" + doc["field"]] += len(doc["bindings"]) if shared_schools > 1 else 0
                tokens = " ".join(index_tokens(context))
                for start, end in passage_offsets(doc["body"]):
                    passage_id += 1
                    text = doc["body"][start:end]
                    conn.execute("INSERT INTO passage VALUES (?,?,?,?,?)", (passage_id, key, start, end, text))
                    conn.execute(
                        "INSERT INTO passage_search(rowid,body,context) VALUES (?,?,?)",
                        (passage_id, " ".join(index_tokens(text)), tokens),
                    )
            report.update(schools=len(schools), offerings=len(valid_offerings), documents=len(documents), passages=passage_id)
            conn.executemany("INSERT INTO metadata VALUES (?,?)", {
                "schema": SCHEMA, "revision": revision, "source_version": native_version,
                "counts": json.dumps(report, sort_keys=True),
            }.items())
            conn.execute("INSERT INTO passage_search(passage_search) VALUES ('optimize')")
            conn.commit()
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("SQLite snapshot integrity check failed")
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return {"schema": SCHEMA, "revision": revision, "source_version": native_version, "counts": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "data/derived/catalog-20261214")
    parser.add_argument("--output", type=Path, default=ROOT / "data/retrieval/catalog-v8.sqlite3")
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.output), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
