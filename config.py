"""Application settings loaded from .env/environment."""

from __future__ import annotations

import os
from pydantic import BaseModel, Field, model_validator
from dotenv import load_dotenv


class Settings(BaseModel):
    hh_client_id: str | None = Field(default=None, alias="HH_CLIENT_ID")
    hh_client_secret: str | None = Field(default=None, alias="HH_CLIENT_SECRET")
    hh_user_agent: str = Field(alias="HH_USER_AGENT")
    database_url: str = Field(alias="DATABASE_URL")

    request_delay_seconds: float = Field(default=2, alias="REQUEST_DELAY_SECONDS")
    hh_api_delay_min_seconds: float = Field(default=2.0, alias="HH_API_DELAY_MIN_SECONDS")
    hh_api_delay_max_seconds: float = Field(default=4.0, alias="HH_API_DELAY_MAX_SECONDS")
    hh_api_max_requests_per_run: int = Field(default=200, alias="HH_API_MAX_REQUESTS_PER_RUN")
    hh_web_max_requests_per_run: int = Field(default=100, alias="HH_WEB_MAX_REQUESTS_PER_RUN")
    hh_api_max_429_per_run: int = Field(default=3, alias="HH_API_MAX_429_PER_RUN")
    hh_web_max_blocked_per_run: int = Field(default=1, alias="HH_WEB_MAX_BLOCKED_PER_RUN")
    hh_api_max_401_403_per_run: int = Field(default=1, alias="HH_API_MAX_401_403_PER_RUN")
    queue_processing_stale_minutes: int = Field(default=15, alias="QUEUE_PROCESSING_STALE_MINUTES")
    hh_web_enable: bool = Field(default=False, alias="HH_WEB_ENABLE")
    parser_version: str = Field(default="1.0.0", alias="PARSER_VERSION")
    max_attempts: int = Field(default=3, alias="MAX_ATTEMPTS")
    captcha_stop: bool = Field(default=True, alias="CAPTCHA_STOP")

    hh_api_base_url: str = Field(default="https://api.hh.ru", alias="HH_API_BASE_URL")
    hh_web_base_url: str = Field(default="https://hh.ru", alias="HH_WEB_BASE_URL")

    google_service_account_json_path: str | None = Field(default=None, alias="GOOGLE_SERVICE_ACCOUNT_JSON_PATH")
    google_spreadsheet_id: str | None = Field(default=None, alias="GOOGLE_SPREADSHEET_ID")
    google_sheet_tab_keywords: str | None = Field(default=None, alias="GOOGLE_SHEET_TAB_KEYWORDS")
    google_sheet_tab_queue_status: str | None = Field(default=None, alias="GOOGLE_SHEET_TAB_QUEUE_STATUS")

    search_keyword_groups: dict[str, list[str]] = {
        "Python": ["Python", "Python developer"],
        "C++": ["C++", "C++ developer"],
        "Rust": ["Rust", "Rust developer"],
    }
    search_area: str = "113"
    per_page: int = 100
    request_timeout: int = 30

    @model_validator(mode="after")
    def validate_delays(self) -> "Settings":
        if self.hh_api_delay_min_seconds <= 0:
            raise ValueError("HH_API_DELAY_MIN_SECONDS must be > 0")
        if self.hh_api_delay_max_seconds <= 0:
            raise ValueError("HH_API_DELAY_MAX_SECONDS must be > 0")
        if self.hh_api_delay_max_seconds < self.hh_api_delay_min_seconds:
            raise ValueError("HH_API_DELAY_MAX_SECONDS must be >= HH_API_DELAY_MIN_SECONDS")
        if self.hh_api_max_requests_per_run <= 0:
            raise ValueError("HH_API_MAX_REQUESTS_PER_RUN must be > 0")
        if self.hh_web_max_requests_per_run <= 0:
            raise ValueError("HH_WEB_MAX_REQUESTS_PER_RUN must be > 0")
        if self.hh_api_max_429_per_run <= 0:
            raise ValueError("HH_API_MAX_429_PER_RUN must be > 0")
        if self.hh_web_max_blocked_per_run <= 0:
            raise ValueError("HH_WEB_MAX_BLOCKED_PER_RUN must be > 0")
        if self.hh_api_max_401_403_per_run <= 0:
            raise ValueError("HH_API_MAX_401_403_PER_RUN must be > 0")
        if self.queue_processing_stale_minutes <= 0:
            raise ValueError("QUEUE_PROCESSING_STALE_MINUTES must be > 0")
        return self

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        data: dict[str, str] = {}
        for field_name, field_info in cls.model_fields.items():
            key = field_info.alias or field_name
            value = os.environ.get(key)
            if value is not None:
                data[key] = value
        return cls.model_validate(data)
