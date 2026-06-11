from __future__ import annotations

from bs4 import BeautifulSoup


def get_text_by_data_qa(soup: BeautifulSoup, value: str) -> str | None:
    node = soup.select_one(f'[data-qa="{value}"]')
    return node.get_text(" ", strip=True) if node else None


def get_all_texts_by_data_qa(soup: BeautifulSoup, value: str) -> list[str]:
    out: list[str] = []
    for node in soup.select(f'[data-qa="{value}"]'):
        text = node.get_text(" ", strip=True)
        if text:
            out.append(text)
    return out


def get_meta_content(soup: BeautifulSoup, attr_name: str, attr_value: str) -> str | None:
    node = soup.find("meta", attrs={attr_name: attr_value})
    if not node:
        return None
    return (node.get("content") or "").strip() or None


def get_first_text(soup: BeautifulSoup, selectors: list[str]) -> str | None:
    for sel in selectors:
        node = soup.select_one(sel)
        if node:
            text = node.get_text(" ", strip=True)
            if text:
                return text
    return None


def extract_skills(soup: BeautifulSoup) -> list[str]:
    out: list[str] = []
    selectors = [
        'li[data-qa="skills-element"]',
        '[data-qa="skills-element"]',
        '[data-qa="bloko-tag__text"]',
        '[data-qa="vacancy-skill"]',
    ]
    for sel in selectors:
        for node in soup.select(sel):
            text = node.get_text(" ", strip=True)
            if text and text not in out:
                out.append(text)
    return out


def extract_page_title(soup: BeautifulSoup) -> str | None:
    if soup.title and soup.title.string:
        return soup.title.string.strip() or None
    return None
