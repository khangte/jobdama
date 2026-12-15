"""링크드인 공고 파서.

확인한 구조 (2026-12 기준, tests/fixtures 참고): 비로그인 공개 페이지. h1.top-card-layout__title(공고명), a.topcard__org-name-link(회사), span.topcard__flavor--bullet(근무지). <title>은 "회사 공고명 — 지역 | LinkedIn"이라 쓰지 않는다
"""

from __future__ import annotations

from dataclasses import replace

from selectolax.lexbor import LexborHTMLParser

from app.models import Posting
from app.collection.urls import NormalizedURL
from app.parsers.common import clean, format_title
from app.parsers.generic import parse_generic


def _text(tree: LexborHTMLParser, selector: str) -> str | None:
    node = tree.css_first(selector)
    return (clean(node.text(separator=" ")) or None) if node is not None else None


def parse_linkedin(html: str, target: NormalizedURL) -> Posting:
    p = parse_generic(html, target)
    tree = LexborHTMLParser(html)
    raw_title = _text(tree, "h1.top-card-layout__title") or p.raw_title
    company = _text(tree, "a.topcard__org-name-link") or p.company
    location = _text(tree, "span.topcard__flavor--bullet") or p.location
    return replace(p, raw_title=raw_title, company=company, location=location,
                   title=format_title(raw_title, company))
