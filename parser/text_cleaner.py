from __future__ import annotations

import re
from bs4 import BeautifulSoup


def normalize_whitespace(text: str) -> str:
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_html_fragment(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup.find_all(["script", "style"]):
        tag.decompose()
    allowed = {"p", "ul", "li", "strong", "br"}
    for tag in soup.find_all(True):
        if tag.name not in allowed:
            tag.unwrap()
            continue
        tag.attrs = {}
    return str(soup)


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(clean_html_fragment(html), "html.parser")
    text = soup.get_text("\n", strip=True)
    lines = [normalize_whitespace(x) for x in text.splitlines()]
    lines = [x for x in lines if x]
    return "\n".join(lines)
