"""호가 데이터의 단지를 국토부 단지와 짝짓습니다."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from .models import Complex
from .sources.base import complex_id, normalize_name

MIN_PREFIX_LEN = 4


class MatchMethod(StrEnum):
    EXACT = "exact"  # 지역·법정동·이름이 모두 같음
    NAME = "name"  # 법정동은 다르거나 비었지만, 같은 지역에 이름이 같은 단지가 하나뿐
    PREFIX = "prefix"  # 한쪽 이름이 다른 쪽으로 시작하고, 그런 단지가 하나뿐


@dataclass(frozen=True)
class Match:
    complex: Complex
    method: MatchMethod


class ComplexMatcher:
    def __init__(self, complexes: Iterable[Complex]) -> None:
        self._by_id: dict[str, Complex] = {}
        self._by_region: dict[str, list[tuple[str, Complex]]] = {}
        for cx in complexes:
            self._by_id[cx.id] = cx
            self._by_region.setdefault(cx.lawd_cd, []).append((normalize_name(cx.name), cx))

    def match(self, lawd_cd: str, dong: str, name: str) -> Match | None:
        exact = self._by_id.get(complex_id(lawd_cd, dong, name))
        if exact is not None:
            return Match(exact, MatchMethod.EXACT)

        target = normalize_name(name)
        if not target:
            return None
        candidates = self._by_region.get(lawd_cd, [])
        norm_dong = normalize_name(dong)
        if norm_dong:
            in_dong = [c for c in candidates if normalize_name(c[1].dong) == norm_dong]
            candidates = in_dong or candidates

        same = [cx for n, cx in candidates if n == target]
        if len(same) == 1:
            return Match(same[0], MatchMethod.NAME)
        if same:
            return None  # 이름이 같은 단지가 여러 개면 짝짓지 않음

        if len(target) < MIN_PREFIX_LEN:
            return None  # "래미안"처럼 짧은 이름은 앞부분 일치로 짝짓지 않음
        prefix = [
            cx
            for n, cx in candidates
            if len(n) >= MIN_PREFIX_LEN and (n.startswith(target) or target.startswith(n))
        ]
        if len(prefix) == 1:
            return Match(prefix[0], MatchMethod.PREFIX)
        return None
