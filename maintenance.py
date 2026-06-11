from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from config import Settings
from db import get_connection
from logger import log_event


def _pg_parts(database_url: str) -> tuple[str, str]:
    parsed = urlparse(database_url)
    dbname = (parsed.path or "").lstrip("/")
    if not parsed.username or not dbname:
        raise RuntimeError("DATABASE_URL must include username and database name")
    return parsed.username, dbname


def _postgres_container_id() -> str:
    result = subprocess.run(
        ["docker", "compose", "ps", "-q", "postgres"],
        check=True,
        capture_output=True,
        text=True,
    )
    container_id = result.stdout.strip()
    if not container_id:
        raise RuntimeError("postgres container is not running")
    return container_id


def handle_dump_postgres(settings: Settings, output: str) -> None:
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("pg_dump") is not None:
        cmd = ["pg_dump", "--format=custom", "--file", str(out), settings.database_url]
        subprocess.run(cmd, check=True)
    else:
        username, dbname = _pg_parts(settings.database_url)
        container_id = _postgres_container_id()
        with out.open("wb") as fh:
            subprocess.run(
                ["docker", "exec", "-i", container_id, "pg_dump", "-U", username, "-d", dbname, "--format=custom"],
                check=True,
                stdout=fh,
            )
    log_event("dump_postgres_done", status="ok", output_path=str(out))


def handle_restore_postgres(settings: Settings, input_path: str, yes: bool) -> None:
    if not yes:
        raise RuntimeError("restore is destructive, rerun with --yes")
    src = Path(input_path)
    if not src.exists():
        raise RuntimeError(f"dump file not found: {src}")
    log_event("restore_postgres_started", status="start", input_path=str(src))
    if shutil.which("pg_restore") is not None:
        cmd = ["pg_restore", "--dbname", settings.database_url, str(src)]
        subprocess.run(cmd, check=True)
    else:
        username, dbname = _pg_parts(settings.database_url)
        container_id = _postgres_container_id()
        with src.open("rb") as fh:
            subprocess.run(
                ["docker", "exec", "-i", container_id, "pg_restore", "-U", username, "-d", dbname],
                check=True,
                stdin=fh,
            )
    log_event("restore_postgres_done", status="ok", input_path=str(src))


def handle_system_summary(settings: Settings) -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT status, COUNT(*)::INTEGER FROM vacancy_queue GROUP BY status ORDER BY status")
            queue_status_rows = cur.fetchall()
            cur.execute("SELECT COUNT(*)::INTEGER FROM vacancy_details")
            vacancy_details_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*)::INTEGER FROM vacancy_keywords")
            vacancy_keywords_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*)::INTEGER FROM analytics_keywords")
            analytics_keywords_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*)::INTEGER FROM analytics_queue_status")
            analytics_queue_status_count = cur.fetchone()[0]

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "queue_status": {k: v for k, v in queue_status_rows},
        "vacancy_details_count": vacancy_details_count,
        "vacancy_keywords_count": vacancy_keywords_count,
        "analytics_keywords_count": analytics_keywords_count,
        "analytics_queue_status_count": analytics_queue_status_count,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    log_event("system_summary_done", status="ok")
