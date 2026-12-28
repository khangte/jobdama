"""공고 글에서 단어를 찾는 규칙. 검색어·필수·제외·직무·기술 단어가 모두 여기를 쓴다."""

from __future__ import annotations

import re
from functools import lru_cache

# 비교할 때 무시하는 글자: 공백, 하이픈, 가운뎃점
_SKIP = r"[\s\-·]"
_SPLIT_RE = re.compile(_SKIP + "+")
_GAP = _SKIP + "*"
# 짧은 한글 단어가 다른 단어의 앞부분일 때. 영업, 강의는 붙어 있을 때만 막는다("영업 무경력")
_NOT_AFTER = {"자바": f"(?!{_GAP}스크립트)", "영업": "(?!무|이익)", "강의": "(?!실)"}


def word_key(word: str) -> str:
    """같은 단어인지 비교하는 키. 대소문자·공백·하이픈·가운뎃점을 지운다."""
    return _SPLIT_RE.sub("", word.lower())


def _patterns(word: str) -> list[str]:
    parts = [p for p in _SPLIT_RE.split(word.lower()) if p]
    core = "".join(parts)
    if not core:
        return []
    own = _GAP.join(map(re.escape, parts))  # 적힌 띄어쓰기 자리는 붙여 써도, 띄어 써도 맞는다
    anywhere = _GAP.join(map(re.escape, core))  # 붙여 적은 단어가 본문에서는 띄어 쓰인 경우
    if re.fullmatch(r"[a-z0-9]+", core):
        # ASCII 경계로 본다(\b는 "Python으로"처럼 한글 조사가 붙으면 경계로 보지 않는다)
        left, right = r"(?<![a-z0-9])", r"(?![a-z0-9])"
        if len(core) <= 2:  # DE·PM 같은 약어는 붙어 있는 그대로만
            return [left + core + right]
        if len(parts) > 1:
            right = r"s?" + right  # "data engineers"
        return [left + own + right, left + anywhere + right]
    if len(core) <= 2:
        return [own + _NOT_AFTER.get(core, "")]
    # 단어 중간에서 시작하면 "운영 업무"가 "영업"처럼 옆 단어와 이어 붙는다
    return [own, r"(?<![0-9a-z가-힣])" + anywhere]


@lru_cache(maxsize=256)
def word_re(words: tuple[str, ...]) -> re.Pattern | None:
    """단어들을 한 정규식으로 묶는다. 단어가 없으면 None."""
    parts = [p for w in words for p in _patterns(w)]
    return re.compile("|".join(parts), re.IGNORECASE) if parts else None


def expand(words: list[str] | tuple[str, ...], synonyms: list[list[str]]) -> tuple[str, ...]:
    """각 단어를 그 단어가 든 동의어 묶음 전체로 늘린다."""
    index = {word_key(w): group for group in synonyms for w in group}
    return tuple(dict.fromkeys(x for w in words for x in index.get(word_key(w), (w,))))


def find(text: str, words: list[str] | tuple[str, ...], synonyms: list[list[str]]) -> re.Match | None:
    """글에서 단어(또는 그 동의어) 하나를 찾는다."""
    pattern = word_re(expand(words, synonyms))
    return pattern.search(text) if pattern else None


def matches_keyword(text: str, keyword: str, synonyms: list[list[str]]) -> bool:
    """검색어 전체가 동의어 묶음에 있으면 그 묶음의 아무 단어, 없으면 검색어의 단어가 모두(각자의 묶음 포함) 있어야 한다."""
    whole = any(word_key(keyword) == word_key(w) for group in synonyms for w in group)
    return all(find(text, (term,), synonyms) for term in ([keyword] if whole else keyword.split()))
