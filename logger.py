"""Structured logger helpers for pipeline events."""

from __future__ import annotations

import json
import logging
from typing import Any


LOG_FIELDS = [
    "run_id",
    "parser_run_id",
    "stage",
    "keyword",
    "keyword_group",
    "search_term",
    "analytics_name",
    "backfill_type",
    "output_path",
    "input_path",
    "sheet_tab",
    "auth_mode",
    "retry_attempt",
    "hh_api_delay_min_seconds",
    "hh_api_delay_max_seconds",
    "api_requests_total",
    "api_429_total",
    "api_401_403_total",
    "web_requests_total",
    "web_blocked_total",
    "limit_name",
    "limit_value",
    "replay_mode",
    "statuses",
    "stale_after_minutes",
    "date_from",
    "date_to",
    "professional_role",
    "found",
    "pages",
    "split_depth",
    "count",
    "updated_count",
    "page",
    "vacancy_id",
    "http_status",
    "status",
    "quality_score",
    "content_hash",
    "uploaded_body_sha256",
    "request_url",
    "final_url",
    "content_type",
    "body_preview",
    "block_reason",
    "block_source",
    "missing_fields",
    "error",
]


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), format="%(message)s")


def log_event(message: str, **kwargs: Any) -> None:
    payload = {"message": message}
    for key in LOG_FIELDS:
        if key in kwargs:
            payload[key] = kwargs[key]
    logging.getLogger("hh_vacancy_collector").info(json.dumps(payload, ensure_ascii=False))
