from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy


def extract_section_keywords(text: str | None, whitelist: list[str]) -> list[str]:
    if not text:
        return []
    patterns: list[tuple[str, re.Pattern[str]]] = []
    for keyword in whitelist:
        escaped = re.escape(keyword)
        patterns.append((keyword, re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)))
    matches: list[str] = []
    seen: set[str] = set()
    for keyword, pattern in patterns:
        if pattern.search(text):
            normalized = keyword.lower().strip()
            if normalized not in seen:
                seen.add(normalized)
                matches.append(keyword)
    return matches


def recompute_section_skills_for_payload(payload: dict, whitelist: list[str]) -> tuple[dict, bool]:
    new_payload = deepcopy(payload)
    description_sections = new_payload.get("description_sections") or {}
    current = new_payload.get("section_skills") or {}
    recomputed = {
        "requirements": extract_section_keywords(description_sections.get("requirements"), whitelist),
        "responsibilities": extract_section_keywords(description_sections.get("responsibilities"), whitelist),
        "conditions": extract_section_keywords(description_sections.get("conditions"), whitelist),
    }
    changed = (
        current.get("requirements", []) != recomputed["requirements"]
        or current.get("responsibilities", []) != recomputed["responsibilities"]
        or current.get("conditions", []) != recomputed["conditions"]
    )
    new_payload["section_skills"] = recomputed
    parse_meta = new_payload.get("parse_meta")
    if isinstance(parse_meta, dict) and not whitelist:
        warnings = parse_meta.get("warnings") or []
        if "section_skills_whitelist_empty" not in warnings:
            warnings.append("section_skills_whitelist_empty")
        parse_meta["warnings"] = warnings
    return new_payload, changed


def compute_payload_canonical_content_hash(payload: dict) -> str:
    canonical_payload = deepcopy(payload)
    parse_meta = canonical_payload.get("parse_meta")
    if isinstance(parse_meta, dict):
        parse_meta["content_hash"] = None
    canonical_bytes = json.dumps(canonical_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(canonical_bytes).hexdigest()
