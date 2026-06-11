from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4, UUID

from analytics.cli import handle_analytics_export_csv, handle_analytics_preview, handle_analytics_rebuild, handle_analytics_sync_google_sheets
from config import Settings
from db import (
    add_vacancy_keywords,
    claim_pending_vacancies,
    create_parser_run,
    enqueue_vacancy_ids,
    finish_parser_run,
    get_analytics_keywords_whitelist,
    get_parser_run,
    get_parser_run_items,
    get_parser_run_items_filtered,
    get_vacancy_details_meta,
    get_vacancy_details_payload,
    init_db,
    insert_parser_run_item,
    list_vacancy_details_payloads,
    mark_blocked,
    mark_done,
    mark_failed,
    mark_skipped,
    queue_record_exists,
    get_queue_record,
    peek_pending_vacancies,
    requeue_stale_processing,
    reset_queue_record,
    reset_queue_record_for_rerun,
    update_vacancy_details_payload_and_content_hash,
    upsert_vacancy_details,
    upsert_vacancy_details_meta,
    vacancy_details_exists,
    vacancy_details_meta_exists,
)
from errors import HHBlockedError, HHCaptchaError, HHForbiddenError, HHNotFoundError, HHUnauthorizedError, ParseError, SafetyPolicyError
from hh_api import HHVacancySearchClient
from html_client import HHHtmlClient
from logger import configure_logging, log_event
from maintenance import handle_dump_postgres, handle_restore_postgres, handle_system_summary
from parser.section_skills import compute_payload_canonical_content_hash, recompute_section_skills_for_payload
from parser.vacancy_parser import HHVacancyParser
from rate_limiter import RateLimiter
from run_stats import HHRunStats


@dataclass
class VacancyProcessResult:
    vacancy_id: str
    status: str
    http_status: int | None = None
    content_hash: str | None = None
    quality_score: float | None = None
    error: str | None = None
    payload: dict | None = None
    exception: Exception | None = None


def handle_init_db(settings: Settings) -> None:
    init_db(settings)


def handle_collect_ids(settings: Settings, date_from: str, date_to: str) -> None:
    run_stats = HHRunStats()
    log_event(
        "hh_api_rate_limit_config",
        status="ok",
        hh_api_delay_min_seconds=settings.hh_api_delay_min_seconds,
        hh_api_delay_max_seconds=settings.hh_api_delay_max_seconds,
    )
    limiter = RateLimiter(settings.hh_api_delay_min_seconds, settings.hh_api_delay_max_seconds)
    try:
        client = HHVacancySearchClient(settings, limiter, run_stats)
        by_keyword_group = client.collect_all_keyword_groups(date_from, date_to)
        all_ids: set[str] = set()
        rows: list[tuple[str, str, str]] = []
        for keyword_group, terms in by_keyword_group.items():
            group_ids: set[str] = set()
            for search_term, ids in terms.items():
                group_ids.update(ids)
                rows.extend((i, keyword_group, search_term) for i in ids)
                log_event("collect_ids_keyword_done", keyword_group=keyword_group, search_term=search_term, status="ok", count=len(ids))
            all_ids.update(group_ids)
            log_event("collect_ids_group_done", keyword_group=keyword_group, status="ok", count=len(group_ids))
        q = enqueue_vacancy_ids(settings, sorted(all_ids))
        k = add_vacancy_keywords(settings, rows)
        log_event("collect_ids_done", status="ok", queue_inserted=q, keyword_inserted=k, unique_ids_total=len(all_ids))
    except SafetyPolicyError as exc:
        log_event(
            "hh_run_stopped_by_safety_policy",
            status="stop",
            limit_name="collect_ids_safety_policy",
            limit_value=1,
            api_requests_total=run_stats.api_requests_total,
            api_429_total=run_stats.api_429_total,
            api_401_403_total=run_stats.api_401_403_total,
            web_requests_total=run_stats.web_requests_total,
            web_blocked_total=run_stats.web_blocked_total,
            error=str(exc),
        )
        raise
    finally:
        log_event(
            "hh_run_counters_snapshot",
            status="ok",
            api_requests_total=run_stats.api_requests_total,
            api_429_total=run_stats.api_429_total,
            api_401_403_total=run_stats.api_401_403_total,
            web_requests_total=run_stats.web_requests_total,
            web_blocked_total=run_stats.web_blocked_total,
        )


def handle_collect_plan(settings: Settings, date_from: str, date_to: str) -> None:
    keyword_groups = [
        {
            "keyword_group": keyword_group,
            "search_terms": search_terms,
        }
        for keyword_group, search_terms in settings.search_keyword_groups.items()
    ]
    log_event(
        "collect_plan_done",
        status="ok",
        count=len(keyword_groups),
        date_from=date_from,
        date_to=date_to,
    )
    print(
        json.dumps(
            {
                "date_from": date_from,
                "date_to": date_to,
                "keyword_groups": keyword_groups,
                "api_delay": {
                    "min_seconds": settings.hh_api_delay_min_seconds,
                    "max_seconds": settings.hh_api_delay_max_seconds,
                },
                "api_limits": {
                    "max_requests_per_run": settings.hh_api_max_requests_per_run,
                    "max_429_per_run": settings.hh_api_max_429_per_run,
                    "max_401_403_per_run": settings.hh_api_max_401_403_per_run,
                },
                "search_area": settings.search_area,
                "per_page": settings.per_page,
                "search_terms_total": sum(len(search_terms) for search_terms in settings.search_keyword_groups.values()),
                "group_count": len(keyword_groups),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def handle_backfill_section_skills(settings: Settings, limit: int | None, keyword_group: str | None) -> None:
    whitelist = get_analytics_keywords_whitelist(settings)
    rows = list_vacancy_details_payloads(settings, limit=limit, keyword_group=keyword_group)
    log_event(
        "backfill_section_skills_started",
        status="start",
        backfill_type="section-skills",
        count=len(rows),
        limit_value=limit,
        keyword_group=keyword_group,
    )
    if not whitelist:
        log_event(
            "backfill_section_skills_done",
            status="ok",
            backfill_type="section-skills",
            count=len(rows),
            updated_count=0,
            limit_value=limit,
            keyword_group=keyword_group,
        )
        return
    updated_count = 0
    for vacancy_id, payload in rows:
        new_payload, changed = recompute_section_skills_for_payload(payload, whitelist)
        if not changed:
            continue
        content_hash = compute_payload_canonical_content_hash(new_payload)
        parse_meta = new_payload.get("parse_meta")
        if isinstance(parse_meta, dict):
            parse_meta["content_hash"] = content_hash
        update_vacancy_details_payload_and_content_hash(settings, vacancy_id, new_payload, content_hash)
        updated_count += 1
        log_event(
            "backfill_section_skills_item_updated",
            vacancy_id=vacancy_id,
            status="ok",
            content_hash=content_hash,
            keyword_group=keyword_group,
        )
    log_event(
        "backfill_section_skills_done",
        status="ok",
        backfill_type="section-skills",
        count=len(rows),
        updated_count=updated_count,
        limit_value=limit,
        keyword_group=keyword_group,
    )


def handle_fetch_details(settings: Settings, limit: int) -> None:
    if not settings.hh_web_enable:
        log_event(
            "hh_run_stopped_by_safety_policy",
            status="stop",
            limit_name="HH_WEB_ENABLE",
            limit_value=0,
            error="real web scraping disabled by safety policy; set HH_WEB_ENABLE=true to allow fetch-details",
        )
        raise SafetyPolicyError("real web scraping disabled by safety policy; set HH_WEB_ENABLE=true to allow fetch-details")
    run_id = uuid4()
    create_parser_run(settings, run_id=run_id, mode="fetch-details", status="running")

    total_processed = 0
    total_done = 0
    total_failed = 0
    total_skipped = 0
    total_blocked = 0
    run_status = "done"

    ids = claim_pending_vacancies(settings, limit=limit, stale_after_minutes=settings.queue_processing_stale_minutes)
    log_event("fetch_details_claimed", status="start", count=len(ids))
    if not ids:
        log_event("fetch_details_no_pending", status="empty", count=0)
        finish_parser_run(settings, run_id, "done", 0, 0, 0, 0, 0)
        return

    run_stats = HHRunStats()
    limiter = RateLimiter(settings.request_delay_seconds)
    html_client = HHHtmlClient(settings, limiter, run_stats)
    section_skills_whitelist = get_analytics_keywords_whitelist(settings)
    parser = HHVacancyParser(
        parser_version=settings.parser_version,
        web_base_url=settings.hh_web_base_url,
        section_skills_whitelist=section_skills_whitelist,
    )

    try:
        for vacancy_id in ids:
            total_processed += 1
            result = process_single_vacancy(settings, vacancy_id, html_client, parser, queue_exists=True, force=False)
            if result.status == "done":
                total_done += 1
                insert_parser_run_item(settings, run_id, vacancy_id, result.status, result.http_status, result.content_hash, result.quality_score, result.error)
                log_event("[fetch] done", vacancy_id=vacancy_id, http_status=result.http_status, status="done", quality_score=result.quality_score, content_hash=result.content_hash)
            elif result.status == "skipped_existing":
                total_done += 1
                insert_parser_run_item(settings, run_id, vacancy_id, result.status, result.http_status, result.content_hash, result.quality_score, result.error)
                log_event("fetch_details_skipped_existing", vacancy_id=vacancy_id, status="skipped_existing", content_hash=result.content_hash)
            elif result.status == "skipped":
                total_skipped += 1
                insert_parser_run_item(settings, run_id, vacancy_id, result.status, result.http_status, result.content_hash, result.quality_score, result.error)
                log_event("[fetch] skipped", vacancy_id=vacancy_id, http_status=result.http_status, status="skipped", error=result.error)
            elif result.status == "blocked":
                total_blocked += 1
                run_status = "blocked"
                insert_parser_run_item(settings, run_id, vacancy_id, result.status, result.http_status, result.content_hash, result.quality_score, result.error)
                log_event("[fetch] blocked", vacancy_id=vacancy_id, http_status=result.http_status, status="blocked", error=result.error)
                if result.exception:
                    raise result.exception
                raise RuntimeError(result.error or "blocked")
            elif result.status == "failed":
                total_failed += 1
                insert_parser_run_item(settings, run_id, vacancy_id, result.status, result.http_status, result.content_hash, result.quality_score, result.error)
                if isinstance(result.exception, SafetyPolicyError):
                    run_status = "failed"
                    log_event(
                        "hh_run_stopped_by_safety_policy",
                        status="stop",
                        vacancy_id=vacancy_id,
                        limit_name="fetch_details_safety_policy",
                        limit_value=1,
                        api_requests_total=run_stats.api_requests_total,
                        api_429_total=run_stats.api_429_total,
                        api_401_403_total=run_stats.api_401_403_total,
                        web_requests_total=run_stats.web_requests_total,
                        web_blocked_total=run_stats.web_blocked_total,
                        error=result.error,
                    )
                    if result.exception:
                        raise result.exception
                    raise RuntimeError(result.error or "safety policy stop")
                log_event("[fetch] failed", vacancy_id=vacancy_id, http_status=result.http_status, status="failed", error=result.error)
    finally:
        log_event(
            "hh_run_counters_snapshot",
            status="ok",
            api_requests_total=run_stats.api_requests_total,
            api_429_total=run_stats.api_429_total,
            api_401_403_total=run_stats.api_401_403_total,
            web_requests_total=run_stats.web_requests_total,
            web_blocked_total=run_stats.web_blocked_total,
        )
        if run_status != "blocked":
            run_status = "failed" if total_failed > 0 else "done"
        finish_parser_run(settings, run_id, run_status, total_processed, total_done, total_failed, total_skipped, total_blocked)


def handle_fetch_plan(settings: Settings, limit: int, stale_after_minutes: int) -> None:
    ids = peek_pending_vacancies(settings, limit)
    items: list[dict] = []
    for vacancy_id in ids:
        record = get_queue_record(settings, vacancy_id)
        meta = get_vacancy_details_meta(settings, vacancy_id)
        items.append(
            {
                "vacancy_id": vacancy_id,
                "queue_status": record["status"] if record else None,
                "attempts": record["attempts"] if record else None,
                "has_details_meta": meta is not None,
                "details_meta_status": meta["status"] if meta else None,
                "would_skip_existing": bool(meta and meta["status"] == "done"),
            }
        )
    log_event("fetch_plan_done", status="ok", count=len(items), limit_value=limit, stale_after_minutes=stale_after_minutes)
    print(
        json.dumps(
            {
                "limit": limit,
                "stale_after_minutes": stale_after_minutes,
                "count": len(items),
                "items": items,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def handle_run(settings: Settings, date_from: str, date_to: str, limit: int) -> None:
    handle_collect_ids(settings, date_from, date_to)
    handle_fetch_details(settings, limit)


def process_single_vacancy(
    settings: Settings,
    vacancy_id: str,
    html_client: HHHtmlClient,
    parser: HHVacancyParser,
    *,
    queue_exists: bool,
    force: bool,
) -> VacancyProcessResult:
    existing_meta = get_vacancy_details_meta(settings, vacancy_id)
    if not force and existing_meta and existing_meta["status"] == "done":
        if queue_exists:
            mark_done(settings, vacancy_id, http_status=None)
        payload = get_vacancy_details_payload(settings, vacancy_id)
        return VacancyProcessResult(
            vacancy_id=vacancy_id,
            status="skipped_existing",
            content_hash=existing_meta["content_hash"],
            payload=payload,
        )

    try:
        http_status, final_url, html = html_client.fetch_vacancy_html(vacancy_id)
        parsed = parser.parse(html=html, vacancy_id=vacancy_id, request_url=final_url)
        parsed.dates.fetched_at = datetime.now(timezone.utc)
        final_payload, canonical_content_hash = HHVacancyParser.build_final_payload_and_canonical_hash(parsed)
        upsert_vacancy_details(settings, vacancy_id=vacancy_id, payload=final_payload)
        upsert_vacancy_details_meta(
            settings=settings,
            vacancy_id=vacancy_id,
            content_hash=canonical_content_hash,
            html_hash=parsed.parse_meta.html_hash,
            parser_version=parsed.parse_meta.parser_version,
            fetched_at=parsed.dates.fetched_at,
            status="done",
            parse_quality_score=parsed.parse_meta.quality_score,
            missing_fields=parsed.parse_meta.missing_fields,
            warnings=parsed.parse_meta.warnings,
            error=None,
        )
        if queue_exists:
            mark_done(settings, vacancy_id, http_status=http_status)
        return VacancyProcessResult(
            vacancy_id=vacancy_id,
            status="done",
            http_status=http_status,
            content_hash=canonical_content_hash,
            quality_score=parsed.parse_meta.quality_score,
            payload=final_payload,
        )
    except HHNotFoundError as exc:
        if queue_exists:
            mark_skipped(settings, vacancy_id, error="not_found", http_status=404)
        return VacancyProcessResult(vacancy_id=vacancy_id, status="skipped", http_status=404, error="not_found", exception=exc)
    except ParseError as exc:
        if queue_exists:
            mark_failed(settings, vacancy_id, error=str(exc), http_status=http_status)
        return VacancyProcessResult(vacancy_id=vacancy_id, status="failed", http_status=http_status, error=str(exc), exception=exc)
    except (HHUnauthorizedError, HHForbiddenError, HHCaptchaError, HHBlockedError) as exc:
        if queue_exists:
            mark_blocked(settings, vacancy_id, error="blocked", http_status=http_status)
        return VacancyProcessResult(vacancy_id=vacancy_id, status="blocked", http_status=http_status, error=str(exc), exception=exc)
    except SafetyPolicyError as exc:
        if queue_exists:
            mark_failed(settings, vacancy_id, error=str(exc), http_status=None)
        return VacancyProcessResult(vacancy_id=vacancy_id, status="failed", error=str(exc), exception=exc)
    except Exception as exc:
        if queue_exists:
            mark_failed(settings, vacancy_id, error=str(exc), http_status=locals().get("http_status"))
        return VacancyProcessResult(
            vacancy_id=vacancy_id,
            status="failed",
            http_status=locals().get("http_status"),
            error=str(exc),
            exception=exc,
        )


def handle_fetch_one(settings: Settings, vacancy_id: str, print_json: bool, force: bool) -> None:
    if not settings.hh_web_enable:
        log_event(
            "hh_run_stopped_by_safety_policy",
            status="stop",
            vacancy_id=vacancy_id,
            limit_name="HH_WEB_ENABLE",
            limit_value=0,
            error="real web scraping disabled by safety policy; set HH_WEB_ENABLE=true to allow fetch-one",
        )
        raise SafetyPolicyError("real web scraping disabled by safety policy; set HH_WEB_ENABLE=true to allow fetch-one")

    queue_exists = queue_record_exists(settings, vacancy_id)
    run_stats = HHRunStats()
    limiter = RateLimiter(settings.request_delay_seconds)
    html_client = HHHtmlClient(settings, limiter, run_stats)
    section_skills_whitelist = get_analytics_keywords_whitelist(settings)
    parser = HHVacancyParser(
        parser_version=settings.parser_version,
        web_base_url=settings.hh_web_base_url,
        section_skills_whitelist=section_skills_whitelist,
    )

    log_event("fetch_one_started", vacancy_id=vacancy_id, status="start")
    try:
        result = process_single_vacancy(settings, vacancy_id, html_client, parser, queue_exists=queue_exists, force=force)
        if result.status == "skipped_existing":
            log_event(
                "fetch_one_skipped_existing",
                vacancy_id=vacancy_id,
                status="skipped_existing",
                content_hash=result.content_hash,
            )
            if print_json:
                print(json.dumps(result.payload, ensure_ascii=False, indent=2))
            return
        if result.status == "done":
            log_event(
                "fetch_one_done",
                vacancy_id=vacancy_id,
                http_status=result.http_status,
                status="done",
                quality_score=result.quality_score,
                content_hash=result.content_hash,
            )
            if print_json:
                print(json.dumps(result.payload, ensure_ascii=False, indent=2))
            return
        if result.status == "failed" and isinstance(result.exception, SafetyPolicyError):
            log_event(
                "hh_run_stopped_by_safety_policy",
                status="stop",
                vacancy_id=vacancy_id,
                limit_name="fetch_one_safety_policy",
                limit_value=1,
                api_requests_total=run_stats.api_requests_total,
                api_429_total=run_stats.api_429_total,
                api_401_403_total=run_stats.api_401_403_total,
                web_requests_total=run_stats.web_requests_total,
                web_blocked_total=run_stats.web_blocked_total,
                error=result.error,
            )
        log_event(
            "fetch_one_failed",
            vacancy_id=vacancy_id,
            http_status=result.http_status,
            status=result.status,
            quality_score=result.quality_score,
            content_hash=result.content_hash,
            error=result.error,
        )
        if result.exception:
            raise result.exception
        raise RuntimeError(result.error or f"fetch-one ended with status={result.status}")
    finally:
        log_event(
            "hh_run_counters_snapshot",
            status="ok",
            api_requests_total=run_stats.api_requests_total,
            api_429_total=run_stats.api_429_total,
            api_401_403_total=run_stats.api_401_403_total,
            web_requests_total=run_stats.web_requests_total,
            web_blocked_total=run_stats.web_blocked_total,
        )


def handle_reparse_local(settings: Settings, html_file: str, vacancy_id: str) -> None:
    with open(html_file, "r", encoding="utf-8") as f:
        html = f.read()
    parser = HHVacancyParser(parser_version=settings.parser_version, section_skills_whitelist=get_analytics_keywords_whitelist(settings))
    parsed = parser.parse(html=html, vacancy_id=vacancy_id, request_url=f"https://hh.ru/vacancy/{vacancy_id}")
    final_payload, _ = HHVacancyParser.build_final_payload_and_canonical_hash(parsed)
    print(json.dumps(final_payload, ensure_ascii=False, indent=2))


def handle_parser_run_show(settings: Settings, run_id: str) -> None:
    run = get_parser_run(settings, UUID(run_id))
    if run is None:
        raise RuntimeError(f"parser run not found: {run_id}")
    items = get_parser_run_items(settings, UUID(run_id))
    print(json.dumps({"run": run, "items": items}, ensure_ascii=False, default=str, indent=2))


def handle_parser_run_replay(settings: Settings, run_id: str, statuses: list[str], mode: str, dry_run: bool) -> None:
    run_uuid = UUID(run_id)
    run = get_parser_run(settings, run_uuid)
    if run is None:
        raise RuntimeError(f"parser run not found: {run_id}")
    items = get_parser_run_items_filtered(settings, run_uuid, statuses)
    if dry_run:
        log_event(
            "parser_run_replay_dry_run",
            parser_run_id=run_id,
            replay_mode=mode,
            statuses=",".join(statuses),
            count=len(items),
            status="ok",
        )
        print(
            json.dumps(
                {
                    "run_id": run_id,
                    "mode": mode,
                    "statuses": statuses,
                    "count": len(items),
                    "vacancy_ids": [item["vacancy_id"] for item in items],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    log_event(
        "parser_run_replay_started",
        parser_run_id=run_id,
        replay_mode=mode,
        statuses=",".join(statuses),
        count=len(items),
        status="start",
    )
    for item in items:
        vacancy_id = item["vacancy_id"]
        if mode == "queue-reset":
            changed = reset_queue_record(settings, vacancy_id)
            if not changed:
                raise RuntimeError(f"queue record not found: {vacancy_id}")
        elif mode == "queue-reset-for-rerun":
            changed = reset_queue_record_for_rerun(settings, vacancy_id)
            if not changed:
                raise RuntimeError(f"queue record not found: {vacancy_id}")
        elif mode == "fetch-one":
            handle_fetch_one(settings, vacancy_id, print_json=False, force=False)
        else:
            raise RuntimeError(f"unsupported replay mode: {mode}")
    log_event(
        "parser_run_replay_done",
        parser_run_id=run_id,
        replay_mode=mode,
        statuses=",".join(statuses),
        count=len(items),
        status="ok",
    )


def handle_queue_requeue_stale(settings: Settings, stale_after_minutes: int) -> None:
    log_event("queue_requeue_stale_started", status="start", stale_after_minutes=stale_after_minutes)
    count = requeue_stale_processing(settings, stale_after_minutes)
    log_event("queue_requeue_stale_done", status="ok", stale_after_minutes=stale_after_minutes, count=count)


def handle_queue_show(settings: Settings, vacancy_id: str) -> None:
    record = get_queue_record(settings, vacancy_id)
    if record is None:
        raise RuntimeError(f"queue record not found: {vacancy_id}")
    log_event("queue_show", vacancy_id=vacancy_id, status=record["status"], error=record["error"])
    print(json.dumps(record, ensure_ascii=False, default=str, indent=2))


def handle_queue_reset(settings: Settings, vacancy_id: str, dry_run: bool) -> None:
    if dry_run:
        record = get_queue_record(settings, vacancy_id)
        log_event("queue_reset_dry_run", vacancy_id=vacancy_id, status=record["status"] if record else None, error=None)
        print(
            json.dumps(
                {
                    "vacancy_id": vacancy_id,
                    "queue_exists": record is not None,
                    "current_status": record["status"] if record else None,
                    "attempts": record["attempts"] if record else None,
                    "action": "reset_queue_only",
                },
                ensure_ascii=False,
                default=str,
                indent=2,
            )
        )
        return
    changed = reset_queue_record(settings, vacancy_id)
    if not changed:
        raise RuntimeError(f"queue record not found: {vacancy_id}")
    record = get_queue_record(settings, vacancy_id)
    log_event("queue_reset_done", vacancy_id=vacancy_id, status=record["status"] if record else "pending", error=record["error"] if record else None)


def handle_queue_reset_for_rerun(settings: Settings, vacancy_id: str, dry_run: bool) -> None:
    if dry_run:
        log_event("queue_reset_for_rerun_dry_run", vacancy_id=vacancy_id, status="ok")
        print(
            json.dumps(
                {
                    "vacancy_id": vacancy_id,
                    "queue_exists": queue_record_exists(settings, vacancy_id),
                    "details_exists": vacancy_details_exists(settings, vacancy_id),
                    "details_meta_exists": vacancy_details_meta_exists(settings, vacancy_id),
                    "action": "reset_for_rerun",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    changed = reset_queue_record_for_rerun(settings, vacancy_id)
    if not changed:
        raise RuntimeError(f"queue record not found: {vacancy_id}")
    record = get_queue_record(settings, vacancy_id)
    log_event("queue_reset_for_rerun_done", vacancy_id=vacancy_id, status=record["status"] if record else "pending")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hh_vacancy_collector", description="HH vacancy collector and analytics CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Create/ensure database schema", description="Create or ensure required database tables")

    p_collect = sub.add_parser("collect-ids", help="Collect vacancy IDs into queue", description="Collect vacancy IDs via HH search and enqueue them")
    p_collect.add_argument("--date-from", required=True)
    p_collect.add_argument("--date-to", required=True)

    p_collect_plan = sub.add_parser("collect-plan", help="Preview collect-ids configuration", description="Read-only preview of search groups, terms and active API guardrails")
    p_collect_plan.add_argument("--date-from", required=True)
    p_collect_plan.add_argument("--date-to", required=True)

    p_fetch = sub.add_parser("fetch-details", help="Fetch vacancy pages and parse into PostgreSQL", description="Process pending queue items: fetch HTML, parse, and store details")
    p_fetch.add_argument("--limit", type=int, default=1000)

    p_fetch_plan = sub.add_parser("fetch-plan", help="Preview next pending queue batch", description="Read-only preview of pending queue items that would be processed next")
    p_fetch_plan.add_argument("--limit", type=int, default=20)
    p_fetch_plan.add_argument("--stale-after-minutes", type=int, default=None)

    p_fetch_one = sub.add_parser("fetch-one", help="Fetch and parse one vacancy by ID", description="Fetch one vacancy HTML, parse it and store result in PostgreSQL")
    p_fetch_one.add_argument("--vacancy-id", required=True)
    p_fetch_one.add_argument("--print-json", action="store_true")
    p_fetch_one.add_argument("--force", action="store_true")

    p_run = sub.add_parser("run", help="Run collect-ids then fetch-details", description="Execute collect-ids then fetch-details in sequence")
    p_run.add_argument("--date-from", required=True)
    p_run.add_argument("--date-to", required=True)
    p_run.add_argument("--limit", type=int, default=1000)

    p_reparse = sub.add_parser("reparse-local", help="Parse local HTML file", description="Parse a local vacancy HTML file and print JSON")
    p_reparse.add_argument("--html-file", required=True)
    p_reparse.add_argument("--vacancy-id", required=True)

    p_backfill = sub.add_parser("backfill", help="Backfill stored PostgreSQL payloads", description="Rewrite stored payload fields without web fetch")
    backfill_sub = p_backfill.add_subparsers(dest="backfill_command", required=True)
    p_backfill_section_skills = backfill_sub.add_parser("section-skills", help="Recompute section_skills in stored payloads", description="Recompute section_skills for existing vacancy_details payloads")
    p_backfill_section_skills.add_argument("--limit", type=int, default=None)
    p_backfill_section_skills.add_argument("--keyword-group")

    p_parser_run = sub.add_parser("parser-run", help="Parser run trace commands", description="Inspect persisted parser run trace")
    parser_run_sub = p_parser_run.add_subparsers(dest="parser_run_command", required=True)
    p_parser_run_show = parser_run_sub.add_parser("show", help="Show one parser run trace", description="Print parser_runs header and parser_run_items as JSON")
    p_parser_run_show.add_argument("--run-id", required=True)
    p_parser_run_replay = parser_run_sub.add_parser("replay", help="Replay selected items from one parser run", description="Replay failed/skipped/blocked items from one parser run")
    p_parser_run_replay.add_argument("--run-id", required=True)
    p_parser_run_replay.add_argument("--statuses", default="failed,blocked,skipped")
    p_parser_run_replay.add_argument("--mode", choices=["queue-reset", "queue-reset-for-rerun", "fetch-one"], default="queue-reset")
    p_parser_run_replay.add_argument("--dry-run", action="store_true")

    p_queue = sub.add_parser("queue", help="Queue maintenance commands", description="Maintenance commands for vacancy queue")
    queue_sub = p_queue.add_subparsers(dest="queue_command", required=True)
    p_show = queue_sub.add_parser("show", help="Show one queue record", description="Print one vacancy_queue record as JSON")
    p_show.add_argument("--vacancy-id", required=True)
    p_reset = queue_sub.add_parser("reset", help="Reset one queue record to pending", description="Reset one vacancy_queue record to pending without changing attempts")
    p_reset.add_argument("--vacancy-id", required=True)
    p_reset.add_argument("--dry-run", action="store_true")
    p_reset_rerun = queue_sub.add_parser("reset-for-rerun", help="Reset queue record and delete parsed artifacts", description="Reset one vacancy_queue record and delete existing vacancy_details and vacancy_details_meta")
    p_reset_rerun.add_argument("--vacancy-id", required=True)
    p_reset_rerun.add_argument("--dry-run", action="store_true")
    p_requeue = queue_sub.add_parser("requeue-stale", help="Return stale processing rows to pending", description="Requeue stale processing rows back to pending")
    p_requeue.add_argument("--stale-after-minutes", type=int, default=None)

    p_analytics = sub.add_parser("analytics", help="Analytics commands", description="Rebuild, preview, export and sync analytics tables")
    analytics_sub = p_analytics.add_subparsers(dest="analytics_command", required=True)
    p_rebuild = analytics_sub.add_parser("rebuild", help="Rebuild analytics tables", description="Rebuild one analytics table or all tables")
    p_rebuild.add_argument("target", choices=["keywords", "queue_status", "all"])
    p_rebuild.add_argument("--group")
    p_sync = analytics_sub.add_parser("sync-google-sheets", help="Sync analytics to Google Sheets", description="Sync one analytics table or all tables to Google Sheets")
    p_sync.add_argument("target", choices=["keywords", "queue_status", "all"])
    p_sync.add_argument("--group")
    p_csv = analytics_sub.add_parser("export-csv", help="Export analytics table to CSV", description="Export one analytics table to CSV file")
    p_csv.add_argument("target", choices=["keywords", "queue_status"])
    p_csv.add_argument("--group")
    p_csv.add_argument("--output", required=True)
    p_preview = analytics_sub.add_parser("preview", help="Preview analytics rows from PostgreSQL", description="Print analytics rows as JSON from PostgreSQL")
    p_preview.add_argument("target", choices=["keywords", "queue_status", "all"])
    p_preview.add_argument("--group")
    p_preview.add_argument("--limit", type=int, default=20)

    p_dump = sub.add_parser("dump-postgres", help="Create PostgreSQL dump", description="Create PostgreSQL custom-format dump via pg_dump")
    p_dump.add_argument("--output", required=True)

    p_restore = sub.add_parser("restore-postgres", help="Restore PostgreSQL dump", description="Restore PostgreSQL dump via pg_restore (requires --yes)")
    p_restore.add_argument("--input", required=True)
    p_restore.add_argument("--yes", action="store_true")

    sub.add_parser("system-summary", help="Print system summary", description="Print operational summary counts from PostgreSQL")

    return parser


def main() -> None:
    args = build_parser().parse_args()
    configure_logging()
    settings = Settings.from_env()

    if args.command == "init-db":
        handle_init_db(settings)
    elif args.command == "collect-plan":
        handle_collect_plan(settings, args.date_from, args.date_to)
    elif args.command == "collect-ids":
        handle_collect_ids(settings, args.date_from, args.date_to)
    elif args.command == "fetch-details":
        handle_fetch_details(settings, args.limit)
    elif args.command == "fetch-plan":
        handle_fetch_plan(settings, args.limit, args.stale_after_minutes or settings.queue_processing_stale_minutes)
    elif args.command == "fetch-one":
        handle_fetch_one(settings, args.vacancy_id, args.print_json, args.force)
    elif args.command == "run":
        handle_run(settings, args.date_from, args.date_to, args.limit)
    elif args.command == "reparse-local":
        handle_reparse_local(settings, args.html_file, args.vacancy_id)
    elif args.command == "backfill" and args.backfill_command == "section-skills":
        handle_backfill_section_skills(settings, args.limit, args.keyword_group)
    elif args.command == "parser-run" and args.parser_run_command == "show":
        handle_parser_run_show(settings, args.run_id)
    elif args.command == "parser-run" and args.parser_run_command == "replay":
        allowed_statuses = {"done", "skipped_existing", "skipped", "failed", "blocked"}
        statuses = [status.strip() for status in args.statuses.split(",") if status.strip()]
        if not statuses or any(status not in allowed_statuses for status in statuses):
            raise RuntimeError("invalid --statuses; allowed: done,skipped_existing,skipped,failed,blocked")
        handle_parser_run_replay(settings, args.run_id, statuses, args.mode, args.dry_run)
    elif args.command == "queue" and args.queue_command == "show":
        handle_queue_show(settings, args.vacancy_id)
    elif args.command == "queue" and args.queue_command == "reset":
        handle_queue_reset(settings, args.vacancy_id, args.dry_run)
    elif args.command == "queue" and args.queue_command == "reset-for-rerun":
        handle_queue_reset_for_rerun(settings, args.vacancy_id, args.dry_run)
    elif args.command == "queue" and args.queue_command == "requeue-stale":
        handle_queue_requeue_stale(settings, args.stale_after_minutes or settings.queue_processing_stale_minutes)
    elif args.command == "analytics" and args.analytics_command == "rebuild":
        handle_analytics_rebuild(settings, args.target, args.group)
    elif args.command == "analytics" and args.analytics_command == "sync-google-sheets":
        handle_analytics_sync_google_sheets(settings, args.target, args.group)
    elif args.command == "analytics" and args.analytics_command == "export-csv":
        handle_analytics_export_csv(settings, args.target, args.output, args.group)
    elif args.command == "analytics" and args.analytics_command == "preview":
        handle_analytics_preview(settings, args.target, args.limit, args.group)
    elif args.command == "dump-postgres":
        handle_dump_postgres(settings, args.output)
    elif args.command == "restore-postgres":
        handle_restore_postgres(settings, args.input, args.yes)
    elif args.command == "system-summary":
        handle_system_summary(settings)


if __name__ == "__main__":
    main()
