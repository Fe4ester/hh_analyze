from __future__ import annotations

from analytics.keywords import KeywordsAnalytics
from analytics.queue_status import QueueStatusAnalytics

ANALYTICS_REGISTRY = {
    "keywords": KeywordsAnalytics(),
    "queue_status": QueueStatusAnalytics(),
}


def get_all_analytics_tables() -> list:
    return list(ANALYTICS_REGISTRY.values())


def get_analytics_table(name: str):
    table = ANALYTICS_REGISTRY.get(name)
    if table is None:
        raise ValueError(f"Unknown analytics table: {name}")
    return table
