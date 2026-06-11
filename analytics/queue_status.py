from __future__ import annotations

import psycopg


class QueueStatusAnalytics:
    name = "queue_status"
    table_name = "analytics_queue_status"

    def ensure_table(self, conn: psycopg.Connection) -> None:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS analytics_queue_status (
                    status TEXT PRIMARY KEY,
                    count INTEGER NOT NULL DEFAULT 0,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )

    def rebuild(self, conn: psycopg.Connection) -> int:
        with conn.cursor() as cur:
            cur.execute("CREATE TEMP TABLE tmp_analytics_queue_status (status TEXT PRIMARY KEY, count INTEGER NOT NULL) ON COMMIT DROP")
            cur.execute(
                """
                INSERT INTO tmp_analytics_queue_status (status, count)
                SELECT status, COUNT(*)::INTEGER AS count
                FROM vacancy_queue
                GROUP BY status
                ORDER BY status ASC
                """
            )
            cur.execute("TRUNCATE analytics_queue_status")
            cur.execute(
                """
                INSERT INTO analytics_queue_status (status, count, updated_at)
                SELECT status, count, NOW()
                FROM tmp_analytics_queue_status
                """
            )
            return cur.rowcount or 0

    def fetch_rows(self, conn: psycopg.Connection) -> list[dict]:
        with conn.cursor() as cur:
            cur.execute("SELECT status, count, updated_at FROM analytics_queue_status ORDER BY status ASC")
            rows = cur.fetchall()
        return [{"status": r[0], "count": r[1], "updated_at": r[2]} for r in rows]

    def google_sheet_headers(self) -> list[str]:
        return ["status", "count", "updated_at"]
