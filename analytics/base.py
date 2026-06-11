from __future__ import annotations

from typing import Protocol
import psycopg


class AnalyticsTable(Protocol):
    name: str
    table_name: str

    def ensure_table(self, conn: psycopg.Connection) -> None: ...

    def rebuild(self, conn: psycopg.Connection) -> None: ...

    def fetch_rows(self, conn: psycopg.Connection) -> list[dict]: ...

    def google_sheet_headers(self) -> list[str]: ...
