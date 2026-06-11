from __future__ import annotations

from pathlib import Path

import gspread
from google.oauth2.service_account import Credentials

from analytics.registry import get_analytics_table, get_all_analytics_tables
from config import Settings
from db import get_connection
from logger import log_event


def _normalize_group_tab_suffix(value: str) -> str:
    out = value.lower().replace("++", "plusplus").replace("+", "plus").replace(" ", "_")
    return "".join(ch for ch in out if ch.isalnum() or ch == "_")


def _tab_name(settings: Settings, analytics_name: str, keyword_group: str | None = None) -> str:
    if analytics_name == "keywords" and keyword_group:
        base = settings.google_sheet_tab_keywords or "keywords"
        return f"{base}_{_normalize_group_tab_suffix(keyword_group)}"
    if analytics_name == "keywords" and settings.google_sheet_tab_keywords:
        return settings.google_sheet_tab_keywords
    if analytics_name == "queue_status" and settings.google_sheet_tab_queue_status:
        return settings.google_sheet_tab_queue_status
    return analytics_name


def _client(settings: Settings) -> gspread.Client:
    if not settings.google_service_account_json_path:
        raise ValueError("GOOGLE_SERVICE_ACCOUNT_JSON_PATH is not set")
    if not settings.google_spreadsheet_id:
        raise ValueError("GOOGLE_SPREADSHEET_ID is not set")
    p = Path(settings.google_service_account_json_path)
    if not p.exists():
        raise ValueError(f"Service account file does not exist: {p}")
    creds = Credentials.from_service_account_file(str(p), scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return gspread.authorize(creds)


def _sync_one(settings: Settings, analytics_name: str, keyword_group: str | None = None) -> None:
    table = get_analytics_table(analytics_name)

    with get_connection(settings) as conn:
        rows = table.fetch_rows(conn, keyword_group=keyword_group) if analytics_name == "keywords" else table.fetch_rows(conn)

    tab = _tab_name(settings, analytics_name, keyword_group=keyword_group)
    log_event("analytics_google_sheets_sync_started", status="start", analytics_name=analytics_name, keyword_group=keyword_group, sheet_tab=tab, count=len(rows))

    gc = _client(settings)
    sh = gc.open_by_key(settings.google_spreadsheet_id)

    try:
        ws = sh.worksheet(tab)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=tab, rows=1000, cols=26)
    except Exception as exc:
        log_event("analytics_google_sheets_sync_failed", status="failed", analytics_name=analytics_name, keyword_group=keyword_group, sheet_tab=tab, error=str(exc))
        raise

    headers = table.google_sheet_headers()
    data_rows = [["" if row.get(h) is None else str(row.get(h)) for h in headers] for row in rows]

    ws.clear()
    ws.update(values=[headers] + data_rows, range_name="A1")
    log_event("analytics_google_sheets_sync_done", status="ok", analytics_name=analytics_name, keyword_group=keyword_group, sheet_tab=tab, count=len(rows))


def sync_analytics_to_google_sheets(settings: Settings, analytics_name: str, keyword_group: str | None = None) -> None:
    if analytics_name == "keywords" and keyword_group is None:
        for group in settings.search_keyword_groups.keys():
            _sync_one(settings, analytics_name, keyword_group=group)
        return
    _sync_one(settings, analytics_name, keyword_group=keyword_group)


def sync_all_analytics_to_google_sheets(settings: Settings) -> None:
    for table in get_all_analytics_tables():
        if table.name == "keywords":
            for group in settings.search_keyword_groups.keys():
                _sync_one(settings, table.name, keyword_group=group)
        else:
            _sync_one(settings, table.name)
