from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import time

import requests

from config import Settings
from errors import HHClientError, HHForbiddenError, HHServerError, HHUnauthorizedError, ParseError, SafetyPolicyError
from logger import log_event
from rate_limiter import RateLimiter
from run_stats import HHRunStats


@dataclass
class SearchSlice:
    keyword: str
    date_from: str
    date_to: str
    professional_role: str | None = None
    depth: int = 0


@dataclass
class SliceStats:
    found: int
    pages: int
    per_page: int
    truncated: bool


class HHVacancySearchClient:
    MAX_RESULTS_WINDOW = 2000
    MAX_PAGES_ALLOWED = 20
    MAX_SPLIT_DEPTH = 12
    ROLE_SHARDS = ["96", "164", "160", "10", "12", "150", "25", "165"]

    def __init__(self, settings: Settings, rate_limiter: RateLimiter, run_stats: HHRunStats) -> None:
        self.settings = settings
        self.rate_limiter = rate_limiter
        self.run_stats = run_stats
        self.session = requests.Session()
        self._access_token: str | None = None
        if not self.settings.hh_client_id or not self.settings.hh_client_secret:
            raise SafetyPolicyError("HH API client credentials are required for OAuth client_credentials token exchange")

    def _counted_request_slot(self) -> None:
        if self.run_stats.api_requests_total >= self.settings.hh_api_max_requests_per_run:
            self._raise_safety_limit("HH_API_MAX_REQUESTS_PER_RUN", self.settings.hh_api_max_requests_per_run)
        self.rate_limiter.wait()
        self.run_stats.api_requests_total += 1

    def _fetch_application_access_token(self) -> str:
        log_event("hh_api_token_fetch_started", status="start", auth_mode="client_credentials")
        try:
            self._counted_request_slot()
            response = self.session.post(
                f"{self.settings.hh_api_base_url}/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.settings.hh_client_id,
                    "client_secret": self.settings.hh_client_secret,
                },
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "HH-User-Agent": self.settings.hh_user_agent,
                },
                timeout=self.settings.request_timeout,
            )
            log_event("hh_api_token_response", status="http", auth_mode="client_credentials", http_status=response.status_code)
            if response.status_code == 429:
                self.run_stats.api_429_total += 1
                if self.run_stats.api_429_total > self.settings.hh_api_max_429_per_run:
                    self._raise_safety_limit("HH_API_MAX_429_PER_RUN", self.settings.hh_api_max_429_per_run)
                raise HHClientError("token_429")
            if response.status_code in (400, 401, 403):
                self.run_stats.api_401_403_total += 1
                if self.run_stats.api_401_403_total > self.settings.hh_api_max_401_403_per_run:
                    self._raise_safety_limit("HH_API_MAX_401_403_PER_RUN", self.settings.hh_api_max_401_403_per_run)
                raise HHClientError(f"token_{response.status_code}")
            response.raise_for_status()
            payload = response.json()
            access_token = payload.get("access_token")
            token_type = str(payload.get("token_type", ""))
            if not access_token or token_type.lower() != "bearer":
                raise ParseError("Malformed token response")
            log_event("hh_api_auth_mode", status="ok", auth_mode="client_credentials")
            log_event("hh_api_token_fetch_done", status="ok", auth_mode="client_credentials")
            return str(access_token)
        except Exception as exc:
            body_preview = ""
            response_obj = locals().get("response")
            if response_obj is not None:
                body_preview = (response_obj.text or "")[:500]
            log_event(
                "hh_api_token_fetch_failed",
                status="failed",
                auth_mode="client_credentials",
                http_status=getattr(response_obj, "status_code", None),
                body_preview=body_preview or None,
                error=str(exc),
            )
            raise

    def _get_access_token(self) -> str:
        if self._access_token is None:
            self._access_token = self._fetch_application_access_token()
        return self._access_token

    def _headers(self) -> dict[str, str]:
        return {
            "HH-User-Agent": self.settings.hh_user_agent,
            "Authorization": f"Bearer {self._get_access_token()}",
        }

    def _raise_safety_limit(self, limit_name: str, limit_value: int) -> None:
        log_event(
            "hh_api_safety_limit_reached",
            status="stop",
            limit_name=limit_name,
            limit_value=limit_value,
            api_requests_total=self.run_stats.api_requests_total,
            api_429_total=self.run_stats.api_429_total,
            api_401_403_total=self.run_stats.api_401_403_total,
        )
        log_event(
            "hh_run_stopped_by_safety_policy",
            status="stop",
            limit_name=limit_name,
            limit_value=limit_value,
            api_requests_total=self.run_stats.api_requests_total,
            api_429_total=self.run_stats.api_429_total,
            api_401_403_total=self.run_stats.api_401_403_total,
            web_requests_total=self.run_stats.web_requests_total,
            web_blocked_total=self.run_stats.web_blocked_total,
        )
        raise SafetyPolicyError("HH API safety limit exceeded for current run")

    def search_page(self, keyword: str, date_from: str, date_to: str, page: int, *, professional_role: str | None = None) -> dict:
        attempts = 0
        auth_retry_attempt = 0
        while True:
            self._counted_request_slot()
            r = self.session.get(
                f"{self.settings.hh_api_base_url}/vacancies",
                params={
                    "text": keyword,
                    "area": self.settings.search_area,
                    "per_page": self.settings.per_page,
                    "page": page,
                    "date_from": date_from,
                    "date_to": date_to,
                    "no_magic": True,
                    **({"professional_role": professional_role} if professional_role else {}),
                },
                headers=self._headers(),
                timeout=self.settings.request_timeout,
            )
            log_event("hh_search_page", keyword=keyword, page=page, professional_role=professional_role, http_status=r.status_code, status="http")
            if r.status_code == 401:
                self.run_stats.api_401_403_total += 1
                if self._access_token is not None and auth_retry_attempt == 0:
                    self._access_token = None
                    auth_retry_attempt = 1
                    log_event("hh_api_token_refreshed_after_401", status="retry", auth_mode="client_credentials", retry_attempt=1)
                    continue
                if self.run_stats.api_401_403_total > self.settings.hh_api_max_401_403_per_run:
                    self._raise_safety_limit("HH_API_MAX_401_403_PER_RUN", self.settings.hh_api_max_401_403_per_run)
                raise HHUnauthorizedError("401")
            if r.status_code == 403:
                self.run_stats.api_401_403_total += 1
                if self.run_stats.api_401_403_total > self.settings.hh_api_max_401_403_per_run:
                    self._raise_safety_limit("HH_API_MAX_401_403_PER_RUN", self.settings.hh_api_max_401_403_per_run)
                raise HHForbiddenError("403")
            if r.status_code == 429:
                self.run_stats.api_429_total += 1
                if self.run_stats.api_429_total > self.settings.hh_api_max_429_per_run:
                    self._raise_safety_limit("HH_API_MAX_429_PER_RUN", self.settings.hh_api_max_429_per_run)
                time.sleep(300)
                continue
            if 500 <= r.status_code <= 599:
                attempts += 1
                if attempts >= self.settings.max_attempts:
                    raise HHServerError(str(r.status_code))
                time.sleep(min(2**attempts, 30))
                continue
            if 400 <= r.status_code <= 499:
                raise HHClientError(str(r.status_code))
            try:
                data = r.json()
            except ValueError as exc:
                raise ParseError("Invalid JSON") from exc
            if not isinstance(data, dict) or "items" not in data or "pages" not in data:
                raise ParseError("Malformed payload")
            return data

    def _max_pages_allowed(self, per_page: int) -> int:
        return min(self.MAX_PAGES_ALLOWED, max(1, self.MAX_RESULTS_WINDOW // max(per_page, 1)))

    def get_slice_stats(self, keyword: str, date_from: str, date_to: str, professional_role: str | None = None) -> SliceStats:
        payload = self.search_page(keyword, date_from, date_to, 0, professional_role=professional_role)
        found = int(payload.get("found", 0))
        pages = int(payload.get("pages", 0))
        per_page = int(payload.get("per_page", self.settings.per_page))
        max_pages_allowed = self._max_pages_allowed(per_page)
        truncated = found > self.MAX_RESULTS_WINDOW or pages > max_pages_allowed
        return SliceStats(found=found, pages=pages, per_page=per_page, truncated=truncated)

    def _collect_slice_ids(self, slice_: SearchSlice, pages: int, per_page: int) -> set[str]:
        ids: set[str] = set()
        first = self.search_page(slice_.keyword, slice_.date_from, slice_.date_to, 0, professional_role=slice_.professional_role)
        ids.update(str(i.get("id")) for i in first["items"] if i.get("id") is not None)
        upper = min(max(pages, 0), self._max_pages_allowed(per_page))
        for page in range(1, upper):
            payload = self.search_page(slice_.keyword, slice_.date_from, slice_.date_to, page, professional_role=slice_.professional_role)
            ids.update(str(i.get("id")) for i in payload["items"] if i.get("id") is not None)
        log_event("slice_collect", keyword=slice_.keyword, date_from=slice_.date_from, date_to=slice_.date_to, professional_role=slice_.professional_role, split_depth=slice_.depth, count=len(ids), status="ok")
        return ids

    @staticmethod
    def _split_date_range(date_from: str, date_to: str) -> tuple[tuple[str, str], tuple[str, str]] | None:
        start = date.fromisoformat(date_from)
        end = date.fromisoformat(date_to)
        if start >= end:
            return None
        delta_days = (end - start).days
        mid = start + timedelta(days=delta_days // 2)
        left = (date_from, mid.isoformat())
        right_from = (mid + timedelta(days=1)).isoformat()
        if right_from > date_to:
            return None
        right = (right_from, date_to)
        return left, right

    def collect_vacancy_ids_adaptive(self, keyword: str, date_from: str, date_to: str) -> list[str]:
        out: set[str] = set()
        stack: list[SearchSlice] = [SearchSlice(keyword=keyword, date_from=date_from, date_to=date_to)]
        while stack:
            s = stack.pop()
            stats = self.get_slice_stats(s.keyword, s.date_from, s.date_to, s.professional_role)
            max_pages_allowed = self._max_pages_allowed(stats.per_page)
            log_event("slice_check", keyword=s.keyword, date_from=s.date_from, date_to=s.date_to, professional_role=s.professional_role, found=stats.found, pages=stats.pages, split_depth=s.depth, status="check")
            if not stats.truncated:
                out.update(self._collect_slice_ids(s, stats.pages, stats.per_page))
                continue
            if s.depth >= self.MAX_SPLIT_DEPTH:
                out.update(self._collect_slice_ids(s, max_pages_allowed, stats.per_page))
                log_event("slice_overflow_unresolved", keyword=s.keyword, date_from=s.date_from, date_to=s.date_to, professional_role=s.professional_role, found=stats.found, pages=stats.pages, split_depth=s.depth, status="overflow")
                continue
            split = self._split_date_range(s.date_from, s.date_to)
            if split:
                (l_from, l_to), (r_from, r_to) = split
                log_event("slice_split", keyword=s.keyword, date_from=s.date_from, date_to=s.date_to, professional_role=s.professional_role, found=stats.found, pages=stats.pages, split_depth=s.depth, status="date_split")
                stack.append(SearchSlice(keyword=s.keyword, date_from=r_from, date_to=r_to, professional_role=s.professional_role, depth=s.depth + 1))
                stack.append(SearchSlice(keyword=s.keyword, date_from=l_from, date_to=l_to, professional_role=s.professional_role, depth=s.depth + 1))
                continue
            if s.professional_role is None:
                log_event("slice_split", keyword=s.keyword, date_from=s.date_from, date_to=s.date_to, professional_role=None, found=stats.found, pages=stats.pages, split_depth=s.depth, status="role_split")
                for role in self.ROLE_SHARDS:
                    stack.append(SearchSlice(keyword=s.keyword, date_from=s.date_from, date_to=s.date_to, professional_role=role, depth=s.depth + 1))
                continue
            out.update(self._collect_slice_ids(s, max_pages_allowed, stats.per_page))
            log_event("slice_overflow_unresolved", keyword=s.keyword, date_from=s.date_from, date_to=s.date_to, professional_role=s.professional_role, found=stats.found, pages=stats.pages, split_depth=s.depth, status="overflow")
        return sorted(out)

    def collect_all_keyword_groups(self, date_from: str, date_to: str) -> dict[str, dict[str, list[str]]]:
        result: dict[str, dict[str, list[str]]] = {}
        for keyword_group, search_terms in self.settings.search_keyword_groups.items():
            group_terms: dict[str, list[str]] = {}
            for search_term in search_terms:
                ids = self.collect_vacancy_ids_adaptive(search_term, date_from, date_to)
                group_terms[search_term] = ids
            result[keyword_group] = group_terms
        return result
