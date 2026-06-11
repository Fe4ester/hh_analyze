from __future__ import annotations

import json

from analytics.export_csv import export_analytics_csv
from analytics.google_sheets import sync_all_analytics_to_google_sheets, sync_analytics_to_google_sheets
from analytics.registry import get_all_analytics_tables, get_analytics_table
from config import Settings
from db import get_connection
from logger import log_event


def handle_analytics_rebuild(settings: Settings, target: str, keyword_group: str | None = None) -> None:
    with get_connection(settings) as conn:
        tables = get_all_analytics_tables() if target == "all" else [get_analytics_table(target)]
        for table in tables:
            table.ensure_table(conn)
            rebuilt = table.rebuild(conn, keyword_group=keyword_group) if table.name == "keywords" else table.rebuild(conn)
            log_event("analytics_rebuild_done", status="ok", analytics_name=table.name, keyword_group=keyword_group if table.name == "keywords" else None, count=rebuilt)
        conn.commit()


def handle_analytics_sync_google_sheets(settings: Settings, target: str, keyword_group: str | None = None) -> None:
    if target == "all":
        sync_all_analytics_to_google_sheets(settings)
    else:
        sync_analytics_to_google_sheets(settings, target, keyword_group=keyword_group)


def handle_analytics_export_csv(settings: Settings, target: str, output: str, keyword_group: str | None = None) -> None:
    export_analytics_csv(settings, target, output, keyword_group=keyword_group)


def handle_analytics_preview(settings: Settings, target: str, limit: int, keyword_group: str | None = None) -> None:
    with get_connection(settings) as conn:
        tables = get_all_analytics_tables() if target == "all" else [get_analytics_table(target)]
        payload: dict[str, list[dict]] = {}
        for table in tables:
            rows = table.fetch_rows(conn, keyword_group=keyword_group) if table.name == "keywords" else table.fetch_rows(conn)
            preview_rows = rows[: max(0, limit)]
            key = table.name if table.name != "keywords" or not keyword_group else f"{table.name}:{keyword_group}"
            payload[key] = preview_rows
            log_event("analytics_preview_done", status="ok", analytics_name=table.name, keyword_group=keyword_group if table.name == "keywords" else None, count=len(preview_rows))
    print(json.dumps(payload, ensure_ascii=False, default=str, indent=2))
