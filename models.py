from __future__ import annotations

from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, Field


class Company(BaseModel):
    id: str | None = None
    name: str | None = None
    url: str | None = None
    raw: str | None = None


class Salary(BaseModel):
    value_from: float | None = Field(default=None, alias="from")
    value_to: float | None = Field(default=None, alias="to")
    currency: str | None = None
    gross: bool | None = None
    period: str | None = None
    raw: str | None = None


class Experience(BaseModel):
    raw: str | None = None
    normalized: str | None = None


class Employment(BaseModel):
    raw: str | None = None
    normalized: str | None = None


class Schedule(BaseModel):
    raw: str | None = None
    normalized: str | None = None


class WorkingHours(BaseModel):
    raw: str | None = None


class WorkFormat(BaseModel):
    raw: str | None = None
    normalized: str | None = None


class Location(BaseModel):
    raw: str | None = None
    city: str | None = None
    region: str | None = None
    country: str | None = None
    address: str | None = None
    metro: list[str] = Field(default_factory=list)
    lat: float | None = None
    lng: float | None = None


class Dates(BaseModel):
    date_posted: datetime | None = None
    valid_through: datetime | None = None
    fetched_at: datetime | None = None


class ApplicantLocationRequirements(BaseModel):
    country: str | None = None


class PageMeta(BaseModel):
    source_page_title: str | None = None
    og_title: str | None = None
    og_image: str | None = None
    twitter_image: str | None = None
    lang: str | None = None
    request_id: str | None = None
    build: str | None = None
    page_name: str | None = None


class DescriptionSections(BaseModel):
    raw: str | None = None
    about: str | None = None
    responsibilities: str | None = None
    requirements: str | None = None
    conditions: str | None = None
    advantages: str | None = None
    why_interesting: str | None = None
    other: list[str] = Field(default_factory=list)


class SectionSkills(BaseModel):
    requirements: list[str] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)


class ParseMeta(BaseModel):
    parser_version: str
    html_hash: str | None = None
    content_hash: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    quality_score: float | None = None
    sources_used: list[str] = Field(default_factory=list)


class Raw(BaseModel):
    json_ld: dict = Field(default_factory=dict)
    selected_text_blocks: list[str] = Field(default_factory=list)


class VacancyStructured(BaseModel):
    vacancy_id: str
    title: str | None = None
    request_url: str | None = None
    canonical_url: str | None = None
    alternate_url: str | None = None
    description_html: str | None = None
    description_text: str | None = None
    key_skills: list[str] = Field(default_factory=list)
    company: Company = Field(default_factory=Company)
    salary: Salary = Field(default_factory=Salary)
    experience: Experience = Field(default_factory=Experience)
    employment: Employment = Field(default_factory=Employment)
    schedule: Schedule = Field(default_factory=Schedule)
    working_hours: WorkingHours = Field(default_factory=WorkingHours)
    work_format: WorkFormat = Field(default_factory=WorkFormat)
    location: Location = Field(default_factory=Location)
    dates: Dates = Field(default_factory=Dates)
    applicant_location_requirements: ApplicantLocationRequirements = Field(default_factory=ApplicantLocationRequirements)
    page_meta: PageMeta = Field(default_factory=PageMeta)
    description_sections: DescriptionSections = Field(default_factory=DescriptionSections)
    section_skills: SectionSkills = Field(default_factory=SectionSkills)
    parse_meta: ParseMeta
    raw: Raw = Field(default_factory=Raw)
    other: dict = Field(default_factory=dict)


class VacancyQueueRecord(BaseModel):
    vacancy_id: str
    status: str
    attempts: int = 0
    http_status: int | None = None
    error: str | None = None
    collected_at: datetime | None = None
    processing_started_at: datetime | None = None
    processed_at: datetime | None = None


class VacancyKeywordRecord(BaseModel):
    vacancy_id: str
    keyword: str


class VacancyDetailsMetaRecord(BaseModel):
    vacancy_id: str
    s3_bucket: str
    s3_key: str
    content_hash: str
    html_hash: str | None = None
    parser_version: str
    fetched_at: datetime
    status: str
    parse_quality_score: float | None = None
    missing_fields: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None


class ParserRunRecord(BaseModel):
    run_id: UUID
    mode: str
    status: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    total_processed: int = 0
    total_done: int = 0
    total_failed: int = 0
    total_skipped: int = 0
    total_blocked: int = 0
