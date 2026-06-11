from __future__ import annotations

import re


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
