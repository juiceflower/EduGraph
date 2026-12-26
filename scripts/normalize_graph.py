# ruff: noqa: E402 -- explicit local backend path bootstrap for offline CLI
"""Deterministic public graph normalization; no graph writes or model calls."""

import argparse
import collections
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.data.normalize import (
    canonical,
    clean_text,
    digest,
    entity_id,
    integer_or_none,
    normalized_name,
    parse_json,
    read_jsonl,
    score_rank,
    university_intro,
    valid_description,
)


def run(args):
    source = ROOT / "data/raw" / args.data_version
    target = ROOT / "data/derived" / args.data_version
    target.mkdir(parents=True, exist_ok=True)
    export = json.loads((source / "manifest.json").read_text(encoding="utf8"))

    def read(name):
        p = source / (name + ".jsonl")
        assert hashlib.sha256(p.read_bytes()).hexdigest() == export["files"][name]["sha256"], (
            "Export hash mismatch"
        )
        return read_jsonl(p)

    raw = {
        label: read(label)
        for label in (
            "university",
            "city",
            "province",
            "main_branch",
            "sub_branch",
            "major",
            "total_line",
        )
    }
    entities, relations, documents, rejected = [], [], [], []
    types = {
        "university": "University",
        "city": "City",
        "province": "Province",
        "main_branch": "MainDiscipline",
        "sub_branch": "SubDiscipline",
    }
    cities = {p["id"]: p for p in raw["city"]}
    provinces = {p["id"]: p for p in raw["province"]}
    university_ids = {p["id"] for p in raw["university"]}
    verified_location = {r["source"]: r["target"] for r in read("university_locate_city")}
    verified_city_province = {r["source"]: r["target"] for r in read("city_belongs_province")}
    university_map = {}

    def base(label, p, kind):
        return {
            "entity_id": entity_id(label, p["id"]),
            "legacy_id": p["id"],
            "legacy_label": label,
            "type": kind,
            "name": p.get("name", ""),
            "normalized_name": normalized_name(p.get("name", "")),
            "data_version": args.data_version,
            "source_record_id": f"{args.data_version}:{label}:{p['id']}",
            "raw_sha256": digest(p),
            "raw_json": canonical(p),
        }

    for label, kind in types.items():
        for p in raw[label]:
            e = base(label, p, kind)
            if label == "university":
                description, ok = university_intro(p.get("intro"))
                tags, tags_ok = parse_json(p.get("honorTags"), list, [])
                cid = verified_location.get(p["id"])
                pid = verified_city_province.get(cid)
                flags = []
                if not ok:
                    flags.append("intro_not_json_list")
                if not tags_ok:
                    flags.append("tags_not_json_list")
                if cid is None:
                    flags.append("missing_verified_location")
                if cid != p.get("fk_city_id"):
                    flags.append("city_property_edge_mismatch")
                if "\ufffd" in canonical(p):
                    flags.append("unicode_replacement_character")
                e.update(
                    description=description,
                    description_valid=valid_description(description),
                    honor_tags=[str(t) for t in tags],
                    city_id=entity_id("city", cid) if cid is not None else None,
                    province_id=entity_id("province", pid) if pid is not None else None,
                    city_name=cities.get(cid, {}).get("name"),
                    province_name=provinces.get(pid, {}).get("name"),
                    establish_time=p.get("establishTime"),
                    quality_flags=flags,
                )
                university_map[p["id"]] = e
            else:
                e["description"] = clean_text(p.get("intro"))
            entities.append(e)
    for filename, source_label, target_label, kind in (
        ("university_has_main", "university", "main_branch", "HAS_DISCIPLINE"),
        ("university_locate_city", "university", "city", "LOCATED_IN"),
        ("city_belongs_province", "city", "province", "BELONGS_TO"),
        ("sub_belongs_main", "sub_branch", "main_branch", "BELONGS_TO"),
    ):
        for r in read(filename):
            relations.append(
                {
                    "source": entity_id(source_label, r["source"]),
                    "target": entity_id(target_label, r["target"]),
                    "kind": kind,
                    "provenance": "source_edge",
                    "data_version": args.data_version,
                }
            )
    concepts = {}
    for entry in raw["major"]:
        p = entry["properties"]
        if not p.get("name") or p.get("fk_university_id") not in university_ids:
            rejected.append(
                {
                    "kind": "major",
                    "id": p.get("id"),
                    "reason": "missing_name_or_university",
                }
            )
            continue
        offering = base("major", p, "MajorOffering")
        offering.update(
            university_id=entity_id("university", p["fk_university_id"]),
            degree=p.get("degree", ""),
            duration=p.get("duration", ""),
            description=clean_text(p.get("detail")),
            career_info=clean_text(p.get("careerInfo")),
            classification_status="source_verified_subset",
        )
        # Provisional concept key includes degree AND taxonomy scope. Uncertain
        # instances stay separate, rather than merging by name alone.
        scope = {
            "name": normalized_name(p["name"]),
            "degree": p.get("degree"),
            "sub_branch": p.get("fk_sub_branch_id"),
        }
        if not scope["degree"] or scope["sub_branch"] not in entry["verified_sub_branch_ids"]:
            scope["unresolved_offering_id"] = p["id"]
        concept_id = entity_id("major_concept", digest(scope))
        concepts.setdefault(
            concept_id,
            {
                "entity_id": concept_id,
                "name": p["name"],
                "normalized_name": scope["name"],
                "type": "MajorConcept",
                "degree": p.get("degree", ""),
                "data_version": args.data_version,
                "identity_rule": "provisional_name_degree_taxonomy_v1",
                "official_code_known": False,
            },
        )
        entities.append(offering)
        relations.extend(
            [
                {
                    "source": offering["university_id"],
                    "target": offering["entity_id"],
                    "kind": "OFFERS",
                    "provenance": "derived_fk_university_id",
                    "data_version": args.data_version,
                },
                {
                    "source": offering["entity_id"],
                    "target": concept_id,
                    "kind": "INSTANCE_OF",
                    "provenance": "derived_concept_key",
                    "data_version": args.data_version,
                },
            ]
        )
        for sid in entry["verified_sub_branch_ids"]:
            relations.append(
                {
                    "source": offering["entity_id"],
                    "target": entity_id("sub_branch", sid),
                    "kind": "BELONGS_TO",
                    "provenance": "source_edge",
                    "data_version": args.data_version,
                }
            )
    entities.extend(concepts.values())
    scores = []
    for p in raw["total_line"]:
        uid, pid = p.get("fk_university_id"), p.get("fk_province_id")
        if uid not in university_ids or pid not in provinces:
            rejected.append(
                {
                    "kind": "score",
                    "raw_sha256": digest(p),
                    "reason": "unresolved_endpoint",
                }
            )
            continue
        s = {
            "record_id": entity_id("total_line", digest(p)),
            "data_version": args.data_version,
            "source_record_id": f"{args.data_version}:total_line:{digest(p)}",
            "raw_sha256": digest(p),
            "raw_json": canonical(p),
            "university_id": entity_id("university", uid),
            "province_id": entity_id("province", pid),
            "year": integer_or_none(p.get("year")),
            "year_raw": p.get("year"),
            "category": p.get("branch"),
            "batch": p.get("batch"),
            "enrollment_type": p.get("enrollmentType"),
            "low_score_raw": p.get("lowScore"),
            "control_score_raw": p.get("controlScore"),
            **score_rank(p.get("lowScore")),
        }
        scores.append(s)
    valid = sorted(
        (u for u in university_map.values() if u["description_valid"]),
        key=lambda u: u["legacy_id"],
    )
    whitelist = valid[: args.rag_limit] if args.rag_limit else valid
    for u in whitelist:
        documents.append(
            {
                "document_id": entity_id("rag_document", u["source_record_id"] + ":intro"),
                "entity_id": u["entity_id"],
                "title": u["name"],
                "text": u["description"],
                "text_sha256": digest(u["description"]),
                "field_path": "intro",
                "source_record_id": u["source_record_id"],
                "data_version": args.data_version,
                "source_kind": "local_historical_graph",
                "source_url": None,
            }
        )
    original_relation_count = len(relations)
    relations = list({(r["kind"], r["source"], r["target"]): r for r in relations}.values())
    manifest = {
        "data_version": args.data_version,
        "normalization_revision": "1.1.0",
        "export_manifest_sha256": digest(export),
        "duplicate_relation_rows_collapsed": original_relation_count - len(relations),
        "rag_whitelist_limit": args.rag_limit,
        "all_valid_university_descriptions": len(valid),
        "entity_counts": dict(collections.Counter(e["type"] for e in entities)),
        "relationship_counts": dict(collections.Counter(r["kind"] for r in relations)),
        "score_records": len(scores),
        "rag_documents": len(documents),
        "rejected": rejected,
        "score_parse_status": dict(collections.Counter(s["parse_status"] for s in scores)),
        "files": {},
    }
    for name, rows in (
        ("entities", entities),
        ("relationships", relations),
        ("scores", scores),
        ("rag_documents", documents),
    ):
        path = target / (name + ".jsonl")
        temporary = path.with_suffix(".tmp")
        temporary.write_text("".join(canonical(row) + "\n" for row in rows), encoding="utf8")
        temporary.replace(path)
        manifest["files"][name] = {
            "rows": len(rows),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    (target / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")
    (ROOT / "data/manifests" / (args.data_version + "-normalized.json")).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(json.dumps({k: v for k, v in manifest.items() if k != "files"}, ensure_ascii=False))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--data-version", default="legacy-20261207-v1")
    p.add_argument(
        "--rag-limit",
        type=int,
        default=200,
        help="0 means all valid descriptions; business code has no whitelist cap",
    )
    args = p.parse_args()
    if args.rag_limit < 0:
        p.error("rag limit must be non-negative")
    if not __import__("re").fullmatch(r"[A-Za-z0-9_-]{1,64}", args.data_version):
        p.error("invalid version")
    run(args)
