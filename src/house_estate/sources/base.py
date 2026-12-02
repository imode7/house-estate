"""데이터 소스 어댑터 인터페이스."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from ..models import Complex, PriceRecord


@dataclass(frozen=True)
class SourceRow:
    """소스에서 읽은 한 줄. 단지 정보와 가격 기록을 함께 갖습니다."""

    complex: Complex
    record: PriceRecord


class PriceSource(Protocol):
    """한 지역·한 달의 가격 기록을 가져오는 소스 (예: 국토부 실거래가)."""

    def fetch_month(self, lawd_cd: str, year_month: str) -> list[SourceRow]: ...


_PAREN = re.compile(r"\(.*?\)|\[.*?\]")
_NON_WORD = re.compile(r"[^0-9a-z가-힣]")
_REPLACEMENTS = [  # 기호를 지운 뒤 적용합니다
    ("e편한세상", "이편한세상"),
    ("ipark", "아이파크"),
    ("skview", "sk뷰"),
    ("xi", "자이"),
]
_SUFFIXES = ("아파트", "apt")


def normalize_name(name: str) -> str:
    """단지 이름 비교용 정규화.

    괄호 안 내용, 공백·기호, '아파트' 접미사를 지우고 표기가 갈리는 브랜드명을 맞춥니다.
    예: "래미안 퍼스티지(반포)" → "래미안퍼스티지", "e편한세상 마포" → "이편한세상마포"
    """
    s = _PAREN.sub("", name.lower())
    s = _NON_WORD.sub("", s)
    for old, new in _REPLACEMENTS:
        s = s.replace(old, new)
    for suffix in _SUFFIXES:
        if s.endswith(suffix) and len(s) > len(suffix):
            s = s[: -len(suffix)]
    return s


def complex_id(lawd_cd: str, dong: str, name: str) -> str:
    """국토부 매매·전월세와 호가 CSV에서 같은 단지가 같은 id를 갖도록 만드는 키.

    매매 API의 aptSeq가 전월세 API에는 없을 수 있어, 지역코드·법정동·정규화 이름을 씁니다.
    """
    return f"{lawd_cd}|{normalize_name(dong)}|{normalize_name(name)}"
