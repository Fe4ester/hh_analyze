from __future__ import annotations

import time
import re
import requests

from config import Settings
from errors import HHBlockedError, HHCaptchaError, HHClientError, HHForbiddenError, HHNotFoundError, HHServerError, HHUnauthorizedError, ParseError, SafetyPolicyError
from logger import log_event
from rate_limiter import RateLimiter
from run_stats import HHRunStats


class HHHtmlClient:
    def __init__(self, settings: Settings, rate_limiter: RateLimiter, run_stats: HHRunStats) -> None:
        self.settings = settings
        self.rate_limiter = rate_limiter
        self.run_stats = run_stats
        self.session = requests.Session()

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": self.settings.hh_user_agent,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
            "Connection": "keep-alive",
        }

    def _raise_safety_limit(self, limit_name: str, limit_value: int) -> None:
        log_event(
            "hh_web_safety_limit_reached",
            status="stop",
            limit_name=limit_name,
            limit_value=limit_value,
            web_requests_total=self.run_stats.web_requests_total,
            web_blocked_total=self.run_stats.web_blocked_total,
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
        raise SafetyPolicyError("HH web request limit exceeded for current run")

    def _detect_block(self, final_url: str, html: str) -> None:
        low_url = final_url.lower()
        if any(x in low_url for x in ("/captcha", "showcaptcha", "antibot")):
            self.run_stats.web_blocked_total += 1
            if self.run_stats.web_blocked_total > self.settings.hh_web_max_blocked_per_run:
                self._raise_safety_limit("HH_WEB_MAX_BLOCKED_PER_RUN", self.settings.hh_web_max_blocked_per_run)
            log_event("hh_html_block_detected", final_url=final_url, block_reason="captcha_url", block_source="url", status="blocked")
            raise HHCaptchaError("captcha_url")
        if "/account/login" in low_url:
            self.run_stats.web_blocked_total += 1
            if self.run_stats.web_blocked_total > self.settings.hh_web_max_blocked_per_run:
                self._raise_safety_limit("HH_WEB_MAX_BLOCKED_PER_RUN", self.settings.hh_web_max_blocked_per_run)
            log_event("hh_html_block_detected", final_url=final_url, block_reason="login_url", block_source="url", status="blocked")
            raise HHBlockedError("login_url")

        visible_text = re.sub(r"<script\\b[^>]*>.*?</script>", " ", html or "", flags=re.IGNORECASE | re.DOTALL)
        visible_text = re.sub(r"<style\\b[^>]*>.*?</style>", " ", visible_text, flags=re.IGNORECASE | re.DOTALL)
        visible_text = re.sub(r"<[^>]+>", " ", visible_text)
        visible_text = re.sub(r"\\s+", " ", visible_text).strip().lower()

        captcha_markers = (
            "подтвердите, что вы не робот",
            "введите символы с картинки",
            "мы считаем, что запросы отправляются роботом",
        )
        blocked_markers = ("доступ ограничен",)

        if any(m in visible_text for m in captcha_markers):
            self.run_stats.web_blocked_total += 1
            if self.run_stats.web_blocked_total > self.settings.hh_web_max_blocked_per_run:
                self._raise_safety_limit("HH_WEB_MAX_BLOCKED_PER_RUN", self.settings.hh_web_max_blocked_per_run)
            log_event("hh_html_block_detected", final_url=final_url, block_reason="captcha_text", block_source="text", status="blocked")
            raise HHCaptchaError("captcha_text")
        if any(m in visible_text for m in blocked_markers):
            self.run_stats.web_blocked_total += 1
            if self.run_stats.web_blocked_total > self.settings.hh_web_max_blocked_per_run:
                self._raise_safety_limit("HH_WEB_MAX_BLOCKED_PER_RUN", self.settings.hh_web_max_blocked_per_run)
            log_event("hh_html_block_detected", final_url=final_url, block_reason="blocked_text", block_source="text", status="blocked")
            raise HHBlockedError("blocked_text")

    def fetch_vacancy_html(self, vacancy_id: str) -> tuple[int, str, str]:
        url = f"{self.settings.hh_web_base_url}/vacancy/{vacancy_id}"
        attempts = 0
        while True:
            if self.run_stats.web_requests_total >= self.settings.hh_web_max_requests_per_run:
                self._raise_safety_limit("HH_WEB_MAX_REQUESTS_PER_RUN", self.settings.hh_web_max_requests_per_run)
            log_event("hh_html_request", vacancy_id=vacancy_id, request_url=url, status="request")
            self.rate_limiter.wait()
            self.run_stats.web_requests_total += 1
            r = self.session.get(url, headers=self._headers(), timeout=self.settings.request_timeout)
            code = r.status_code
            log_event(
                "hh_html_response",
                vacancy_id=vacancy_id,
                http_status=code,
                final_url=str(r.url),
                content_type=r.headers.get("Content-Type"),
                status="response",
            )
            if code >= 400:
                log_event(
                    "hh_html_error_body",
                    vacancy_id=vacancy_id,
                    http_status=code,
                    final_url=str(r.url),
                    content_type=r.headers.get("Content-Type"),
                    body_preview=(r.text or "")[:500],
                    status="response_error",
                )
            if code == 401:
                raise HHUnauthorizedError("401")
            if code == 403:
                raise HHForbiddenError("403")
            if code == 404:
                raise HHNotFoundError("404")
            if code == 429:
                time.sleep(300)
                continue
            if 500 <= code <= 599:
                attempts += 1
                if attempts >= self.settings.max_attempts:
                    raise HHServerError(str(code))
                time.sleep(min(2**attempts, 30))
                continue
            if 400 <= code <= 499:
                raise HHClientError(str(code))
            html = r.text or ""
            final_url = str(r.url)
            self._detect_block(final_url, html)
            if code == 200 and not html.strip():
                raise ParseError("empty html")
            return code, final_url, html
