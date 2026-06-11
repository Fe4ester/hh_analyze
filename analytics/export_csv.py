from __future__ import annotations

import csv
from pathlib import Path

from analytics.registry import get_analytics_table
from config import Settings
from db import get_connection
from logger import log_event


def export_analytics_csv(settings: Settings, analytics_name: str, output: str, keyword_group: str | None = None) -> None:
    table = get_analytics_table(analytics_name)

    with get_connection(settings) as conn:
        rows = table.fetch_rows(conn, keyword_group=keyword_group) if analytics_name == "keywords" else table.fetch_rows(conn)

    headers = table.google_sheet_headers()
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for row in rows:
            writer.writerow({h: row.get(h) for h in headers})

    log_event("analytics_csv_export_done", status="ok", analytics_name=analytics_name, keyword_group=keyword_group, count=len(rows), output_path=str(out))
