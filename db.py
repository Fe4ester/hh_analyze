from __future__ import annotations

import json
from datetime import datetime
from uuid import UUID

import psycopg
from config import Settings


DDL = """
CREATE TABLE IF NOT EXISTS vacancy_queue (
    vacancy_id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','processing','done','failed','skipped','blocked')),
    attempts INTEGER NOT NULL DEFAULT 0,
    http_status INTEGER,
    error TEXT,
    collected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processing_started_at TIMESTAMPTZ,
    processed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS vacancy_keywords (
    vacancy_id TEXT NOT NULL,
    keyword_group TEXT NOT NULL,
    search_term TEXT NOT NULL,
    PRIMARY KEY (vacancy_id, keyword_group, search_term)
);

CREATE TABLE IF NOT EXISTS vacancy_details (
    vacancy_id TEXT PRIMARY KEY,
    payload JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS vacancy_details_meta (
    vacancy_id TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    html_hash TEXT,
    parser_version TEXT NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL,
    parse_quality_score DOUBLE PRECISION,
    missing_fields JSONB,
    warnings JSONB,
    error TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS parser_runs (
    run_id UUID PRIMARY KEY,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    total_processed INTEGER NOT NULL DEFAULT 0,
    total_done INTEGER NOT NULL DEFAULT 0,
    total_failed INTEGER NOT NULL DEFAULT 0,
    total_skipped INTEGER NOT NULL DEFAULT 0,
    total_blocked INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS parser_run_items (
    run_id UUID NOT NULL,
    vacancy_id TEXT NOT NULL,
    status TEXT NOT NULL,
    http_status INTEGER,
    content_hash TEXT,
    quality_score DOUBLE PRECISION,
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (run_id, vacancy_id)
);

CREATE TABLE IF NOT EXISTS analytics_keywords (
    keyword_group TEXT NOT NULL,
    keyword TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (keyword_group, keyword)
);

CREATE TABLE IF NOT EXISTS analytics_queue_status (
    status TEXT PRIMARY KEY,
    count INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

# rest unchanged

def get_connection(settings: Settings) -> psycopg.Connection:
    return psycopg.connect(settings.database_url)

def init_db(settings: Settings) -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(DDL)
        conn.commit()

def enqueue_vacancy_ids(settings: Settings, vacancy_ids: list[str]) -> int:
    if not vacancy_ids:
        return 0
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO vacancy_queue (vacancy_id) VALUES (%s) ON CONFLICT (vacancy_id) DO NOTHING", [(v,) for v in vacancy_ids])
            inserted = cur.rowcount or 0
        conn.commit()
    return inserted

def add_vacancy_keywords(settings: Settings, rows: list[tuple[str, str, str]]) -> int:
    if not rows:
        return 0
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO vacancy_keywords (vacancy_id, keyword_group, search_term) VALUES (%s, %s, %s) ON CONFLICT (vacancy_id, keyword_group, search_term) DO NOTHING",
                rows,
            )
            inserted = cur.rowcount or 0
        conn.commit()
    return inserted


def requeue_stale_processing(settings: Settings, stale_after_minutes: int) -> int:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE vacancy_queue SET status='failed', error='max_attempts_exceeded', processed_at=NOW() WHERE status='processing' AND attempts >= %s",
                (settings.max_attempts,),
            )
            cur.execute(
                """
                UPDATE vacancy_queue
                SET status='pending', processing_started_at=NULL
                WHERE status='processing'
                  AND attempts < %s
                  AND processing_started_at < NOW() - (%s || ' minutes')::interval
                """,
                (settings.max_attempts, stale_after_minutes),
            )
            changed = cur.rowcount or 0
        conn.commit()
    return changed

def claim_pending_vacancies(settings: Settings, limit: int, stale_after_minutes: int = 60) -> list[str]:
    requeue_stale_processing(settings, stale_after_minutes)
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE vacancy_queue SET status='failed', error='max_attempts_exceeded', processed_at=NOW() WHERE status='pending' AND attempts >= %s", (settings.max_attempts,))
            cur.execute("""
                WITH cte AS (
                    SELECT vacancy_id FROM vacancy_queue WHERE status='pending' AND attempts < %s
                    ORDER BY collected_at LIMIT %s FOR UPDATE SKIP LOCKED
                )
                UPDATE vacancy_queue q
                SET status='processing', processing_started_at=NOW(), attempts=q.attempts+1
                FROM cte WHERE q.vacancy_id = cte.vacancy_id
                RETURNING q.vacancy_id
            """, (settings.max_attempts, limit))
            rows = cur.fetchall()
        conn.commit()
    return [row[0] for row in rows]


def peek_pending_vacancies(settings: Settings, limit: int) -> list[str]:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT vacancy_id
                FROM vacancy_queue
                WHERE status = 'pending' AND attempts < %s
                ORDER BY collected_at
                LIMIT %s
                """,
                (settings.max_attempts, limit),
            )
            rows = cur.fetchall()
    return [row[0] for row in rows]


def queue_record_exists(settings: Settings, vacancy_id: str) -> bool:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM vacancy_queue WHERE vacancy_id = %s LIMIT 1", (vacancy_id,))
            row = cur.fetchone()
    return row is not None


def get_queue_record(settings: Settings, vacancy_id: str) -> dict | None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT vacancy_id, status, attempts, http_status, error, collected_at, processing_started_at, processed_at
                FROM vacancy_queue
                WHERE vacancy_id = %s
                """,
                (vacancy_id,),
            )
            row = cur.fetchone()
    if row is None:
        return None
    return {
        "vacancy_id": row[0],
        "status": row[1],
        "attempts": row[2],
        "http_status": row[3],
        "error": row[4],
        "collected_at": row[5],
        "processing_started_at": row[6],
        "processed_at": row[7],
    }


def reset_queue_record(settings: Settings, vacancy_id: str) -> bool:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE vacancy_queue
                SET
                  status = 'pending',
                  error = NULL,
                  http_status = NULL,
                  processing_started_at = NULL,
                  processed_at = NULL
                WHERE vacancy_id = %s
                """,
                (vacancy_id,),
            )
            changed = (cur.rowcount or 0) > 0
        conn.commit()
    return changed


def reset_queue_record_for_rerun(settings: Settings, vacancy_id: str) -> bool:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM vacancy_queue WHERE vacancy_id = %s LIMIT 1", (vacancy_id,))
            exists = cur.fetchone() is not None
            if not exists:
                conn.rollback()
                return False
            cur.execute(
                """
                UPDATE vacancy_queue
                SET
                  status = 'pending',
                  error = NULL,
                  http_status = NULL,
                  processing_started_at = NULL,
                  processed_at = NULL
                WHERE vacancy_id = %s
                """,
                (vacancy_id,),
            )
            cur.execute("DELETE FROM vacancy_details WHERE vacancy_id = %s", (vacancy_id,))
            cur.execute("DELETE FROM vacancy_details_meta WHERE vacancy_id = %s", (vacancy_id,))
        conn.commit()
    return True


def get_vacancy_details_meta(settings: Settings, vacancy_id: str) -> dict | None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT vacancy_id, status, content_hash, updated_at, fetched_at, error
                FROM vacancy_details_meta
                WHERE vacancy_id = %s
                """,
                (vacancy_id,),
            )
            row = cur.fetchone()
    if row is None:
        return None
    return {
        "vacancy_id": row[0],
        "status": row[1],
        "content_hash": row[2],
        "updated_at": row[3],
        "fetched_at": row[4],
        "error": row[5],
    }


def get_vacancy_details_payload(settings: Settings, vacancy_id: str) -> dict | None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT payload FROM vacancy_details WHERE vacancy_id = %s", (vacancy_id,))
            row = cur.fetchone()
    return row[0] if row is not None else None


def vacancy_details_exists(settings: Settings, vacancy_id: str) -> bool:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM vacancy_details WHERE vacancy_id = %s LIMIT 1", (vacancy_id,))
            row = cur.fetchone()
    return row is not None


def vacancy_details_meta_exists(settings: Settings, vacancy_id: str) -> bool:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM vacancy_details_meta WHERE vacancy_id = %s LIMIT 1", (vacancy_id,))
            row = cur.fetchone()
    return row is not None

def mark_done(settings: Settings, vacancy_id: str, http_status: int | None = None) -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE vacancy_queue SET status='done', processed_at=NOW(), http_status=%s WHERE vacancy_id=%s", (http_status, vacancy_id))
        conn.commit()

def mark_failed(settings: Settings, vacancy_id: str, error: str, http_status: int | None = None) -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE vacancy_queue SET status='failed', processed_at=NOW(), error=%s, http_status=%s WHERE vacancy_id=%s", (error, http_status, vacancy_id))
        conn.commit()

def mark_skipped(settings: Settings, vacancy_id: str, error: str | None = None, http_status: int | None = None) -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE vacancy_queue SET status='skipped', processed_at=NOW(), error=%s, http_status=%s WHERE vacancy_id=%s", (error, http_status, vacancy_id))
        conn.commit()

def mark_blocked(settings: Settings, vacancy_id: str, error: str | None = None, http_status: int | None = None) -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE vacancy_queue SET status='blocked', processed_at=NOW(), error=%s, http_status=%s WHERE vacancy_id=%s", (error, http_status, vacancy_id))
        conn.commit()

def upsert_vacancy_details(settings: Settings, vacancy_id: str, payload: dict) -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO vacancy_details (vacancy_id, payload, updated_at) VALUES (%s, %s::jsonb, NOW()) ON CONFLICT (vacancy_id) DO UPDATE SET payload=EXCLUDED.payload, updated_at=NOW()", (vacancy_id, json.dumps(payload, ensure_ascii=False)))
        conn.commit()

def upsert_vacancy_details_meta(settings: Settings, vacancy_id: str, content_hash: str, html_hash: str | None, parser_version: str, fetched_at: datetime, status: str, parse_quality_score: float | None, missing_fields: list[str], warnings: list[str], error: str | None) -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO vacancy_details_meta (
                    vacancy_id, content_hash, html_hash, parser_version,
                    fetched_at, status, parse_quality_score, missing_fields, warnings, error, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, NOW())
                ON CONFLICT (vacancy_id) DO UPDATE SET
                    content_hash=EXCLUDED.content_hash,
                    html_hash=EXCLUDED.html_hash,
                    parser_version=EXCLUDED.parser_version,
                    fetched_at=EXCLUDED.fetched_at,
                    status=EXCLUDED.status,
                    parse_quality_score=EXCLUDED.parse_quality_score,
                    missing_fields=EXCLUDED.missing_fields,
                    warnings=EXCLUDED.warnings,
                    error=EXCLUDED.error,
                    updated_at=NOW()
            """, (vacancy_id, content_hash, html_hash, parser_version, fetched_at, status, parse_quality_score, json.dumps(missing_fields, ensure_ascii=False), json.dumps(warnings, ensure_ascii=False), error))
        conn.commit()

def create_parser_run(settings: Settings, run_id: UUID, mode: str, status: str = "running") -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO parser_runs (run_id, mode, status) VALUES (%s, %s, %s) ON CONFLICT (run_id) DO NOTHING", (run_id, mode, status))
        conn.commit()

def finish_parser_run(settings: Settings, run_id: UUID, status: str, total_processed: int, total_done: int, total_failed: int, total_skipped: int, total_blocked: int) -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE parser_runs SET status=%s, finished_at=NOW(), total_processed=%s, total_done=%s, total_failed=%s, total_skipped=%s, total_blocked=%s WHERE run_id=%s", (status, total_processed, total_done, total_failed, total_skipped, total_blocked, run_id))
        conn.commit()


def insert_parser_run_item(
    settings: Settings,
    run_id: UUID,
    vacancy_id: str,
    status: str,
    http_status: int | None,
    content_hash: str | None,
    quality_score: float | None,
    error: str | None,
) -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO parser_run_items (
                    run_id, vacancy_id, status, http_status, content_hash, quality_score, error
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (run_id, vacancy_id) DO UPDATE SET
                    status=EXCLUDED.status,
                    http_status=EXCLUDED.http_status,
                    content_hash=EXCLUDED.content_hash,
                    quality_score=EXCLUDED.quality_score,
                    error=EXCLUDED.error
                """,
                (run_id, vacancy_id, status, http_status, content_hash, quality_score, error),
            )
        conn.commit()


def get_parser_run(settings: Settings, run_id: UUID) -> dict | None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT run_id, mode, status, started_at, finished_at, total_processed, total_done, total_failed, total_skipped, total_blocked
                FROM parser_runs
                WHERE run_id = %s
                """,
                (run_id,),
            )
            row = cur.fetchone()
    if row is None:
        return None
    return {
        "run_id": str(row[0]),
        "mode": row[1],
        "status": row[2],
        "started_at": row[3],
        "finished_at": row[4],
        "total_processed": row[5],
        "total_done": row[6],
        "total_failed": row[7],
        "total_skipped": row[8],
        "total_blocked": row[9],
    }


def get_parser_run_items(settings: Settings, run_id: UUID) -> list[dict]:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT vacancy_id, status, http_status, content_hash, quality_score, error, created_at
                FROM parser_run_items
                WHERE run_id = %s
                ORDER BY created_at, vacancy_id
                """,
                (run_id,),
            )
            rows = cur.fetchall()
    return [
        {
            "vacancy_id": row[0],
            "status": row[1],
            "http_status": row[2],
            "content_hash": row[3],
            "quality_score": row[4],
            "error": row[5],
            "created_at": row[6],
        }
        for row in rows
    ]


def get_parser_run_items_filtered(settings: Settings, run_id: UUID, statuses: list[str]) -> list[dict]:
    if not statuses:
        return []
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT vacancy_id, status, http_status, content_hash, quality_score, error, created_at
                FROM parser_run_items
                WHERE run_id = %s AND status = ANY(%s)
                ORDER BY created_at, vacancy_id
                """,
                (run_id, statuses),
            )
            rows = cur.fetchall()
    return [
        {
            "vacancy_id": row[0],
            "status": row[1],
            "http_status": row[2],
            "content_hash": row[3],
            "quality_score": row[4],
            "error": row[5],
            "created_at": row[6],
        }
        for row in rows
    ]


def get_analytics_keywords_whitelist(settings: Settings, keyword_group: str | None = None) -> list[str]:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            if keyword_group is None:
                cur.execute("SELECT DISTINCT keyword FROM analytics_keywords ORDER BY keyword")
            else:
                cur.execute("SELECT DISTINCT keyword FROM analytics_keywords WHERE keyword_group = %s ORDER BY keyword", (keyword_group,))
            rows = cur.fetchall()
    return [row[0] for row in rows if row[0]]


def list_vacancy_details_payloads(settings: Settings, limit: int | None = None, keyword_group: str | None = None) -> list[tuple[str, dict]]:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            if keyword_group is None:
                if limit is None:
                    cur.execute("SELECT vacancy_id, payload FROM vacancy_details ORDER BY updated_at, vacancy_id")
                else:
                    cur.execute("SELECT vacancy_id, payload FROM vacancy_details ORDER BY updated_at, vacancy_id LIMIT %s", (limit,))
            else:
                if limit is None:
                    cur.execute(
                        """
                        SELECT vd.vacancy_id, vd.payload
                        FROM vacancy_details vd
                        JOIN (
                            SELECT DISTINCT vacancy_id
                            FROM vacancy_keywords
                            WHERE keyword_group = %s
                        ) vk ON vk.vacancy_id = vd.vacancy_id
                        ORDER BY vd.updated_at, vd.vacancy_id
                        """,
                        (keyword_group,),
                    )
                else:
                    cur.execute(
                        """
                        SELECT vd.vacancy_id, vd.payload
                        FROM vacancy_details vd
                        JOIN (
                            SELECT DISTINCT vacancy_id
                            FROM vacancy_keywords
                            WHERE keyword_group = %s
                        ) vk ON vk.vacancy_id = vd.vacancy_id
                        ORDER BY vd.updated_at, vd.vacancy_id
                        LIMIT %s
                        """,
                        (keyword_group, limit),
                    )
            rows = cur.fetchall()
    return [(row[0], row[1]) for row in rows]


def update_vacancy_details_payload_and_content_hash(settings: Settings, vacancy_id: str, payload: dict, content_hash: str) -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE vacancy_details SET payload=%s::jsonb, updated_at=NOW() WHERE vacancy_id=%s",
                (json.dumps(payload, ensure_ascii=False), vacancy_id),
            )
            cur.execute(
                "UPDATE vacancy_details_meta SET content_hash=%s, updated_at=NOW() WHERE vacancy_id=%s",
                (content_hash, vacancy_id),
            )
        conn.commit()
