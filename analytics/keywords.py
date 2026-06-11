from __future__ import annotations

import psycopg


class KeywordsAnalytics:
    name = "keywords"
    table_name = "analytics_keywords"

    def ensure_table(self, conn: psycopg.Connection) -> None:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS analytics_keywords (
                    keyword_group TEXT NOT NULL,
                    keyword TEXT NOT NULL,
                    count INTEGER NOT NULL DEFAULT 0,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (keyword_group, keyword)
                )
                """
            )

    def rebuild(self, conn: psycopg.Connection, keyword_group: str | None = None) -> int:
        with conn.cursor() as cur:
            cur.execute(
                "CREATE TEMP TABLE tmp_analytics_keywords (keyword_group TEXT NOT NULL, keyword TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY (keyword_group, keyword)) ON COMMIT DROP"
            )
            if keyword_group is None:
                cur.execute(
                    """
                    INSERT INTO tmp_analytics_keywords (keyword_group, keyword, count)
                    SELECT grouped.keyword_group, grouped.keyword, COUNT(*)::INTEGER AS count
                    FROM (
                        SELECT DISTINCT groups.vacancy_id, groups.keyword_group, skills.keyword
                        FROM (
                            SELECT DISTINCT vacancy_id, keyword_group
                            FROM vacancy_keywords
                        ) groups
                        JOIN vacancy_details vd ON vd.vacancy_id = groups.vacancy_id
                        JOIN LATERAL (
                            SELECT jsonb_array_elements_text(vd.payload->'key_skills') AS keyword
                            WHERE jsonb_typeof(vd.payload->'key_skills') = 'array'
                            UNION ALL
                            SELECT jsonb_array_elements_text(vd.payload->'section_skills'->'requirements') AS keyword
                            WHERE jsonb_typeof(vd.payload->'section_skills'->'requirements') = 'array'
                            UNION ALL
                            SELECT jsonb_array_elements_text(vd.payload->'section_skills'->'responsibilities') AS keyword
                            WHERE jsonb_typeof(vd.payload->'section_skills'->'responsibilities') = 'array'
                            UNION ALL
                            SELECT jsonb_array_elements_text(vd.payload->'section_skills'->'conditions') AS keyword
                            WHERE jsonb_typeof(vd.payload->'section_skills'->'conditions') = 'array'
                        ) skills ON TRUE
                        WHERE skills.keyword IS NOT NULL
                          AND btrim(skills.keyword) <> ''
                    ) grouped
                    GROUP BY grouped.keyword_group, grouped.keyword
                    ORDER BY grouped.keyword_group ASC, count DESC, keyword ASC
                    """
                )
                cur.execute("TRUNCATE analytics_keywords")
            else:
                cur.execute(
                    """
                    INSERT INTO tmp_analytics_keywords (keyword_group, keyword, count)
                    SELECT grouped.keyword_group, grouped.keyword, COUNT(*)::INTEGER AS count
                    FROM (
                        SELECT DISTINCT groups.vacancy_id, groups.keyword_group, skills.keyword
                        FROM (
                            SELECT DISTINCT vacancy_id, keyword_group
                            FROM vacancy_keywords
                            WHERE keyword_group = %s
                        ) groups
                        JOIN vacancy_details vd ON vd.vacancy_id = groups.vacancy_id
                        JOIN LATERAL (
                            SELECT jsonb_array_elements_text(vd.payload->'key_skills') AS keyword
                            WHERE jsonb_typeof(vd.payload->'key_skills') = 'array'
                            UNION ALL
                            SELECT jsonb_array_elements_text(vd.payload->'section_skills'->'requirements') AS keyword
                            WHERE jsonb_typeof(vd.payload->'section_skills'->'requirements') = 'array'
                            UNION ALL
                            SELECT jsonb_array_elements_text(vd.payload->'section_skills'->'responsibilities') AS keyword
                            WHERE jsonb_typeof(vd.payload->'section_skills'->'responsibilities') = 'array'
                            UNION ALL
                            SELECT jsonb_array_elements_text(vd.payload->'section_skills'->'conditions') AS keyword
                            WHERE jsonb_typeof(vd.payload->'section_skills'->'conditions') = 'array'
                        ) skills ON TRUE
                        WHERE skills.keyword IS NOT NULL
                          AND btrim(skills.keyword) <> ''
                    ) grouped
                    GROUP BY grouped.keyword_group, grouped.keyword
                    ORDER BY grouped.keyword_group ASC, count DESC, keyword ASC
                    """,
                    (keyword_group,),
                )
                cur.execute("DELETE FROM analytics_keywords WHERE keyword_group = %s", (keyword_group,))
            cur.execute(
                """
                INSERT INTO analytics_keywords (keyword_group, keyword, count, updated_at)
                SELECT keyword_group, keyword, count, NOW()
                FROM tmp_analytics_keywords
                """
            )
            return cur.rowcount or 0

    def fetch_rows(self, conn: psycopg.Connection, keyword_group: str | None = None) -> list[dict]:
        with conn.cursor() as cur:
            if keyword_group is None:
                cur.execute(
                    "SELECT keyword_group, keyword, count, updated_at FROM analytics_keywords ORDER BY keyword_group ASC, count DESC, keyword ASC"
                )
            else:
                cur.execute(
                    "SELECT keyword_group, keyword, count, updated_at FROM analytics_keywords WHERE keyword_group = %s ORDER BY count DESC, keyword ASC",
                    (keyword_group,),
                )
            rows = cur.fetchall()
        return [{"keyword_group": r[0], "keyword": r[1], "count": r[2], "updated_at": r[3]} for r in rows]

    def google_sheet_headers(self) -> list[str]:
        return ["keyword_group", "keyword", "count", "updated_at"]
