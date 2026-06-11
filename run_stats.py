from __future__ import annotations

from dataclasses import dataclass


@dataclass
class HHRunStats:
    api_requests_total: int = 0
    api_429_total: int = 0
    api_401_403_total: int = 0
    web_requests_total: int = 0
    web_blocked_total: int = 0
