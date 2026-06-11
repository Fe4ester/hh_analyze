from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from bs4 import BeautifulSoup

from errors import ParseError
from models import ApplicantLocationRequirements, Company, Dates, DescriptionSections, Employment, Experience, Location, PageMeta, ParseMeta, Raw, Salary, Schedule, VacancyStructured, WorkFormat, WorkingHours
from parser.json_ld import extract_job_posting_json_ld
from parser.salary_parser import parse_salary
from parser.section_skills import extract_section_keywords
from parser.selectors import extract_page_title, extract_skills, get_meta_content, get_text_by_data_qa
from parser.text_cleaner import clean_html_fragment, html_to_text


class HHVacancyParser:
    def __init__(self, parser_version: str, web_base_url: str = "https://hh.ru", section_skills_whitelist: list[str] | None = None) -> None:
        self.parser_version = parser_version
        self.web_base_url = web_base_url.rstrip("/")
        self.section_skills_whitelist = section_skills_whitelist or []

    def parse(self, html: str, vacancy_id: str, request_url: str) -> VacancyStructured:
        soup = BeautifulSoup(html, "html.parser")
        json_ld = extract_job_posting_json_ld(html)
        sources_used: set[str] = set()

        title = (json_ld.get("title") if json_ld else None) or None
        if title:
            sources_used.add("json_ld")
        if not title:
            title = get_text_by_data_qa(soup, "vacancy-title")
            if title:
                sources_used.add("data_qa")
        if not title:
            title = get_meta_content(soup, "property", "og:title")
            if title:
                sources_used.add("meta")
        if not title:
            title = get_text_by_data_qa(soup, "bloko-header-1") or (soup.find("h1").get_text(" ", strip=True) if soup.find("h1") else None) or extract_page_title(soup)
            if title:
                sources_used.add("fallback")
        if not title:
            raise ParseError("missing title")

        desc_node = soup.select_one('[data-qa="vacancy-description"]')
        description_html = ""
        if desc_node:
            description_html = clean_html_fragment(str(desc_node))
            sources_used.add("data_qa")
        elif json_ld.get("description"):
            description_html = clean_html_fragment(str(json_ld.get("description")))
            sources_used.add("json_ld")
        description_text = html_to_text(description_html)
        if not description_text:
            raise ParseError("missing description")

        company_name = None
        company_url = None
        company_id = None
        if isinstance(json_ld.get("hiringOrganization"), dict):
            company_name = json_ld["hiringOrganization"].get("name")
            if company_name:
                sources_used.add("json_ld")
        if not company_name:
            company_name = get_text_by_data_qa(soup, "vacancy-company-name")
            if company_name:
                sources_used.add("data_qa")
        employer_link = soup.select_one('a[href*="/employer/"]')
        if employer_link and employer_link.get("href"):
            company_url = employer_link.get("href")
            if company_url.startswith("/"):
                company_url = f"{self.web_base_url}{company_url}"
            m = re.search(r"/employer/(\d+)", company_url)
            if m:
                company_id = m.group(1)
            sources_used.add("data_qa")

        salary_raw = get_text_by_data_qa(soup, "vacancy-salary")
        if not salary_raw and isinstance(json_ld.get("baseSalary"), dict):
            base_salary = json_ld.get("baseSalary") or {}
            value = base_salary.get("value")
            currency = base_salary.get("currency")
            if isinstance(value, dict):
                parts: list[str] = []
                if value.get("minValue") is not None:
                    parts.append(f"от {value.get('minValue')}")
                if value.get("maxValue") is not None:
                    parts.append(f"до {value.get('maxValue')}")
                if currency:
                    parts.append(str(currency))
                salary_raw = " ".join(parts) if parts else None
            # TODO: support more JSON-LD baseSalary shapes if encountered.
            if salary_raw:
                sources_used.add("json_ld")
        salary: Salary = parse_salary(salary_raw)

        location_raw = get_text_by_data_qa(soup, "vacancy-view-raw-address") or get_text_by_data_qa(soup, "vacancy-view-location")
        if location_raw:
            sources_used.add("data_qa")
        location_city = None
        location_region = None
        location_country = None
        location_address = None
        if isinstance(json_ld.get("jobLocation"), dict):
            addr = json_ld.get("jobLocation", {}).get("address")
            if isinstance(addr, dict):
                location_country = addr.get("addressCountry")
                location_city = addr.get("addressLocality")
                location_region = addr.get("addressRegion")
                location_address = addr.get("streetAddress")
                if any([location_country, location_city, location_region, location_address]):
                    sources_used.add("json_ld")

        skills = extract_skills(soup)
        if skills:
            sources_used.add("data_qa")

        date_posted = json_ld.get("datePosted") if json_ld else None
        valid_through = json_ld.get("validThrough") if json_ld else None
        if date_posted or valid_through:
            sources_used.add("json_ld")

        page_title = extract_page_title(soup)
        og_title = get_meta_content(soup, "property", "og:title")
        og_image = get_meta_content(soup, "property", "og:image")
        twitter_image = get_meta_content(soup, "name", "twitter:image")
        lang = soup.html.get("lang") if soup.html else None
        if og_title or og_image or twitter_image or lang:
            sources_used.add("meta")

        exp = get_text_by_data_qa(soup, "vacancy-experience") or get_text_by_data_qa(soup, "vacancy-experience-text")
        empl = get_text_by_data_qa(soup, "vacancy-view-employment-mode") or get_text_by_data_qa(soup, "vacancy-employment-mode")
        sched = get_text_by_data_qa(soup, "vacancy-view-employment-form") or get_text_by_data_qa(soup, "vacancy-schedule")
        wh = get_text_by_data_qa(soup, "working-hours") or get_text_by_data_qa(soup, "vacancy-working-hours")
        wf = get_text_by_data_qa(soup, "work-formats") or get_text_by_data_qa(soup, "vacancy-work-format")
        canonical_url = None
        canonical_node = soup.select_one('link[rel=\"canonical\"]')
        if canonical_node and canonical_node.get("href"):
            canonical_url = canonical_node.get("href")
            sources_used.add("meta")

        global_vars_blob = None
        for script in soup.find_all("script"):
            txt = script.get_text(" ", strip=False) if script else ""
            if "globalVars" in txt:
                global_vars_blob = txt
                break
        request_id = None
        build = None
        page_name = None
        if global_vars_blob:
            req = re.search(r'\"requestId\"\\s*:\\s*\"([^\"]+)\"', global_vars_blob)
            bld = re.search(r'\"build\"\\s*:\\s*\"([^\"]+)\"', global_vars_blob)
            pg = re.search(r'\"pageName\"\\s*:\\s*\"([^\"]+)\"', global_vars_blob)
            request_id = req.group(1) if req else None
            build = bld.group(1) if bld else None
            page_name = pg.group(1) if pg else None
            if request_id or build or page_name:
                sources_used.add("meta")

        warnings: list[str] = []
        if not company_name:
            warnings.append("company_missing")
        if not skills:
            warnings.append("skills_missing")
        if not self.section_skills_whitelist:
            warnings.append("section_skills_whitelist_empty")

        description_sections = self._extract_description_sections(description_text)

        model = VacancyStructured(
            vacancy_id=vacancy_id,
            request_url=request_url,
            alternate_url=f"{self.web_base_url}/vacancy/{vacancy_id}",
            title=title,
            canonical_url=canonical_url,
            company=Company(id=company_id, name=company_name, url=company_url),
            salary=salary,
            experience=Experience(raw=exp, normalized=self._normalize_experience(exp)),
            employment=Employment(raw=empl, normalized=empl),
            schedule=Schedule(raw=sched, normalized=sched),
            working_hours=WorkingHours(raw=wh),
            work_format=WorkFormat(raw=wf, normalized=wf),
            location=Location(raw=location_raw, city=location_city, region=location_region, country=location_country, address=location_address),
            description_html=description_html,
            description_text=description_text,
            key_skills=skills,
            dates=Dates(
                date_posted=datetime.fromisoformat(date_posted.replace("Z", "+00:00")) if date_posted else None,
                valid_through=datetime.fromisoformat(valid_through.replace("Z", "+00:00")) if valid_through else None,
            ),
            applicant_location_requirements=ApplicantLocationRequirements(
                country=(json_ld.get("applicantLocationRequirements") or {}).get("name") if isinstance(json_ld.get("applicantLocationRequirements"), dict) else None
            ),
            page_meta=PageMeta(source_page_title=page_title, og_title=og_title, og_image=og_image, twitter_image=twitter_image, lang=lang, request_id=request_id, build=build, page_name=page_name),
            description_sections=description_sections,
            section_skills={
                "requirements": extract_section_keywords(description_sections.requirements, self.section_skills_whitelist),
                "responsibilities": extract_section_keywords(description_sections.responsibilities, self.section_skills_whitelist),
                "conditions": extract_section_keywords(description_sections.conditions, self.section_skills_whitelist),
            },
            raw=Raw(json_ld=json_ld, selected_text_blocks=[description_text]),
            parse_meta=ParseMeta(parser_version=self.parser_version),
        )

        missing_fields: list[str] = []
        score = 0
        if model.title:
            score += 20
        else:
            missing_fields.append("title")
        if model.company.name:
            score += 15
        else:
            missing_fields.append("company.name")
        if model.description_text:
            score += 15
        else:
            missing_fields.append("description_text")
        if model.location.raw:
            score += 10
        else:
            missing_fields.append("location.raw")
        if model.dates.date_posted:
            score += 10
        else:
            missing_fields.append("dates.date_posted")
        if model.key_skills:
            score += 10
        else:
            missing_fields.append("key_skills")
        if model.employment.raw or model.schedule.raw or model.experience.raw:
            score += 10
        else:
            missing_fields.append("employment/schedule/experience")
        score += 10

        model.parse_meta.html_hash = hashlib.sha256(html.encode("utf-8")).hexdigest()
        model.parse_meta.missing_fields = missing_fields
        model.parse_meta.warnings = warnings
        model.parse_meta.sources_used = sorted(sources_used)
        model.parse_meta.quality_score = float(score)
        if score < 60:
            model.parse_meta.warnings.append("low_parse_quality")

        return model

    @staticmethod
    def _normalize_experience(raw: str | None) -> str | None:
        if not raw:
            return None
        low = raw.lower().replace(" ", "")
        if "нетопыта" in low:
            return "noExperience"
        if "1–3" in low or "1-3" in low:
            return "between1And3"
        if "3–6" in low or "3-6" in low:
            return "between3And6"
        if "более6" in low:
            return "moreThan6"
        return raw

    @staticmethod
    def _extract_description_sections(description_text: str) -> DescriptionSections:
        lines = [x.strip() for x in description_text.splitlines() if x.strip()]
        responsibilities_lines: list[str] = []
        requirements_lines: list[str] = []
        conditions_lines: list[str] = []
        mode = None
        for line in lines:
            low = line.lower()
            if "ты будешь" in low or low.startswith("обязанности:") or low == "обязанности":
                mode = "resp"
                continue
            if "что для нас важно" in low or low.startswith("требования:") or low == "требования":
                mode = "req"
                continue
            if "мы предлагаем" in low or "будет плюсом" in low or low.startswith("условия:") or low == "условия":
                mode = "cond" if (low.startswith("условия:") or low == "условия") else None
            if mode == "resp":
                responsibilities_lines.append(line)
            elif mode == "req":
                requirements_lines.append(line)
            elif mode == "cond":
                conditions_lines.append(line)
        return DescriptionSections(
            raw=description_text,
            responsibilities="\\n".join(responsibilities_lines) if responsibilities_lines else None,
            requirements="\\n".join(requirements_lines) if requirements_lines else None,
            conditions="\\n".join(conditions_lines) if conditions_lines else None,
        )

    @staticmethod
    def build_final_payload_and_canonical_hash(vacancy: VacancyStructured) -> tuple[dict, str]:
        """Build payload and canonical hash.

        Canonical policy: hash is calculated over payload where
        parse_meta.content_hash is temporarily null. Function mutates model
        intentionally by setting final parse_meta.content_hash value.
        """
        vacancy.parse_meta.content_hash = None
        canonical_payload = vacancy.model_dump(mode="json", by_alias=True)
        canonical_bytes = json.dumps(canonical_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        canonical_hash = hashlib.sha256(canonical_bytes).hexdigest()
        vacancy.parse_meta.content_hash = canonical_hash
        final_payload = vacancy.model_dump(mode="json", by_alias=True)
        return final_payload, canonical_hash
