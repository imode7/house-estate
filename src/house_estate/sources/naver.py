"""네이버 부동산 호가 수집.

네이버는 부동산 API를 공식 제공하지 않습니다. 이 모듈은 웹사이트(new.land.naver.com)가
내부적으로 호출하는 API를 씁니다. 응답 구조와 차단 정책이 예고 없이 바뀔 수 있고, 네이버
이용약관과 충돌할 수 있으므로 개인 조회 용도로만 쓰세요. 요청 간 딜레이를 줄이지 마세요.

호출 방식은 naver-land-mcp(https://github.com/Seonh0/naver-land-mcp, MIT 라이선스)를
참고했습니다. 라이선스 전문은 THIRD_PARTY_NOTICES.md 에 있습니다.

흐름:
1. 메인 페이지 HTML에서 JWT 토큰을 찾아 Authorization 헤더에 씁니다.
2. 구 코드(국토부 시군구 코드 + "00000") → 하위 법정동 목록
3. 법정동 → 아파트 단지 목록 (거래 유형별 매물 수 포함)
4. 매물이 많은 단지부터 매물 목록을 받아 AskRow 로 바꿉니다.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import httpx

from ..config import Region
from ..models import DealType
from .ask_csv import AskRow

API_BASE = "https://new.land.naver.com/api"
MAIN_PAGE_URL = "https://new.land.naver.com/complexes"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BROWSER_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": MAIN_PAGE_URL,
}

REQUEST_DELAY_SEC = 0.5  # 요청 간 최소 딜레이. 줄이면 IP 차단 위험이 커집니다
RETRY_DELAY_SEC = 5.0  # 429 또는 네트워크 오류 시 대기
MAX_RETRIES = 3
MAX_ARTICLE_PAGES = 20
DEFAULT_MAX_COMPLEXES = 25  # 지역·거래 유형마다 매물이 많은 단지 몇 곳까지 받을지

TRADE_TYPE_CODES: dict[DealType, str] = {
    DealType.SALE: "A1",
    DealType.JEONSE: "B1",
    DealType.MONTHLY: "B2",
}
# 단지 목록에서 거래 유형별 매물 수가 들어 있는 필드
_COUNT_KEYS: dict[DealType, str] = {
    DealType.SALE: "dealCount",
    DealType.JEONSE: "leaseCount",
    DealType.MONTHLY: "rentCount",
}

_JWT_PATTERN = re.compile(r"eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+")
_EOK = re.compile(r"(\d+)\s*억")


class NaverApiError(RuntimeError):
    pass


def parse_price(text: str | None) -> int | None:
    """네이버 가격 문자열을 만원 단위로 바꿉니다.

    "32억" → 320000, "6억 5,000" → 65000, "9,500" → 9500, "" → None
    """
    s = (text or "").strip()
    if not s:
        return None
    total = 0
    m = _EOK.search(s)
    if m:
        total += int(m.group(1)) * 10000
        s = s[m.end() :]
    digits = re.match(r"\d+", s.replace(",", "").strip())
    if digits:
        total += int(digits.group(0))
    return total if total > 0 else None


def parse_floor(text: str | None) -> int | None:
    """"12/25" → 12, "고/25"·"B1/20"·"" → None"""
    head = (text or "").split("/")[0].strip()
    return int(head) if head.isdigit() else None


def parse_confirm_date(text: str | None, fallback: date) -> date:
    """매물 확인일 "20261120" → date(2026, 11, 20). 없거나 잘못되면 fallback."""
    s = (text or "").strip()
    try:
        return date(int(s[:4]), int(s[4:6]), int(s[6:8]))
    except ValueError:
        return fallback


def article_to_ask(
    article: dict[str, Any],
    *,
    lawd_cd: str,
    dong: str,
    complex_name: str,
    deal_type: DealType,
    today: date,
) -> AskRow | None:
    """매물 하나를 AskRow 로 바꿉니다. 가격이나 전용면적이 없으면 None."""
    amount = parse_price(article.get("dealOrWarrantPrc"))
    area = article.get("area2")  # 전용면적 (area1 은 공급면적)
    if amount is None or not isinstance(area, int | float) or area <= 0:
        return None
    rent: int | None = None
    if deal_type is DealType.MONTHLY:
        raw_rent = article.get("rentPrc")
        rent = raw_rent if isinstance(raw_rent, int) else parse_price(str(raw_rent or ""))
        if not rent:
            return None
    return AskRow(
        ref=f"네이버 매물 {article.get('articleNo', '?')}",
        lawd_cd=lawd_cd,
        dong=dong,
        complex_name=complex_name,
        deal_type=deal_type,
        area_m2=float(area),
        floor=parse_floor(article.get("floorInfo")),
        price=amount if deal_type is DealType.SALE else None,
        deposit=None if deal_type is DealType.SALE else amount,
        monthly_rent=rent,
        checked_date=parse_confirm_date(article.get("articleConfirmYmd"), today),
    )


class NaverLandClient:
    """세션·토큰·요청 간격을 관리하는 네이버 부동산 내부 API 클라이언트."""

    def __init__(
        self,
        http: httpx.Client | None = None,
        *,
        delay: float = REQUEST_DELAY_SEC,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = http or httpx.Client(timeout=10, follow_redirects=True)
        self._delay = delay
        self._sleep = sleep
        self._token: str | None = None
        self._last_request: float | None = None

    def _throttle(self) -> None:
        if self._last_request is not None:
            wait = self._delay - (time.monotonic() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = time.monotonic()

    def _ensure_token(self) -> str:
        if self._token is None:
            self._throttle()
            resp = self._http.get(MAIN_PAGE_URL, headers={"User-Agent": USER_AGENT})
            if resp.status_code != 200:
                raise NaverApiError(f"네이버 메인 페이지 HTTP {resp.status_code}")
            tokens = _JWT_PATTERN.findall(resp.text)
            if not tokens:
                raise NaverApiError("네이버 메인 페이지에서 인증 토큰을 찾지 못했습니다")
            self._token = tokens[0]
        return self._token

    def get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        token = self._ensure_token()
        headers = {**BROWSER_HEADERS, "Authorization": f"Bearer {token}"}
        last_error = ""
        for _ in range(MAX_RETRIES):
            self._throttle()
            try:
                resp = self._http.get(f"{API_BASE}{path}", params=params, headers=headers)
            except httpx.HTTPError as e:
                last_error = str(e)
                self._sleep(RETRY_DELAY_SEC)
                continue
            if resp.status_code == 429:
                last_error = "HTTP 429 (요청 과다)"
                self._sleep(RETRY_DELAY_SEC)
                continue
            if resp.status_code != 200:
                raise NaverApiError(f"네이버 API HTTP {resp.status_code} ({path})")
            data = resp.json()
            if not isinstance(data, dict):
                raise NaverApiError(f"네이버 API 응답 형식이 예상과 다릅니다 ({path})")
            if data.get("error"):
                err = data["error"]
                raise NaverApiError(f"네이버 API 오류 {err.get('code')}: {err.get('message')}")
            return data
        raise NaverApiError(f"네이버 API 재시도 {MAX_RETRIES}회 실패 ({path}): {last_error}")

    def dongs(self, lawd_cd: str) -> list[dict[str, Any]]:
        """구 하위 법정동 목록. 네이버 구 코드는 시군구 코드 + "00000" 입니다."""
        data = self.get("/regions/list", {"cortarNo": f"{lawd_cd}00000"})
        return [d for d in data.get("regionList") or [] if d.get("cortarType") == "sec"]

    def complexes(self, dong_cortar_no: str) -> list[dict[str, Any]]:
        data = self.get(
            "/regions/complexes",
            {"cortarNo": dong_cortar_no, "realEstateType": "APT", "order": ""},
        )
        return list(data.get("complexList") or [])

    def articles(self, complex_no: str, deal_type: DealType) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for page in range(1, MAX_ARTICLE_PAGES + 1):
            data = self.get(
                f"/articles/complex/{complex_no}",
                {"tradeType": TRADE_TYPE_CODES[deal_type], "order": "rank", "page": str(page)},
            )
            batch = data.get("articleList") or []
            result.extend(batch)
            if not batch or not data.get("isMoreData"):
                break
        return result


@dataclass
class RegionCrawl:
    region: Region
    asks: list[AskRow] = field(default_factory=list)
    complexes_crawled: int = 0
    skipped_articles: int = 0
    errors: list[str] = field(default_factory=list)


def crawl_region(
    client: NaverLandClient,
    region: Region,
    deal_types: Iterable[DealType],
    *,
    max_complexes: int = DEFAULT_MAX_COMPLEXES,
    today: date,
) -> RegionCrawl:
    """한 지역의 호가를 모읍니다.

    region.dongs 가 있으면 그 법정동만 돕니다. 거래 유형마다 매물이 많은 단지부터
    max_complexes 곳까지 받습니다 (0이면 전부). 단지 하나가 실패해도 나머지는 계속 받습니다.
    """
    out = RegionCrawl(region=region)
    complexes: list[tuple[str, dict[str, Any]]] = []  # (법정동 이름, 단지)
    for dong in client.dongs(region.lawd_cd):
        name = str(dong.get("cortarName") or "")
        if region.dongs and name not in region.dongs:
            continue
        complexes.extend((name, c) for c in client.complexes(str(dong["cortarNo"])))

    for deal_type in deal_types:
        key = _COUNT_KEYS[deal_type]
        targets = sorted(
            (pair for pair in complexes if (pair[1].get(key) or 0) > 0),
            key=lambda pair: pair[1].get(key) or 0,
            reverse=True,
        )
        if max_complexes > 0:
            targets = targets[:max_complexes]
        for dong_name, cx in targets:
            complex_no = str(cx.get("complexNo") or "")
            complex_name = str(cx.get("complexName") or "")
            if not complex_no:
                continue
            try:
                articles = client.articles(complex_no, deal_type)
            except NaverApiError as e:
                out.errors.append(f"{complex_name}: {e}")
                continue
            out.complexes_crawled += 1
            for article in articles:
                ask = article_to_ask(
                    article,
                    lawd_cd=region.lawd_cd,
                    dong=dong_name,
                    complex_name=complex_name,
                    deal_type=deal_type,
                    today=today,
                )
                if ask is None:
                    out.skipped_articles += 1
                else:
                    out.asks.append(ask)
    return out


def parse_deal_types(text: str) -> list[DealType]:
    """"sale,jeonse" 또는 "매매,전세" → [DealType.SALE, DealType.JEONSE]. 빈 값이면 전부."""
    names = {"매매": DealType.SALE, "전세": DealType.JEONSE, "월세": DealType.MONTHLY}
    names.update({t.value: t for t in DealType})
    items = [t.strip().lower() for t in text.split(",") if t.strip()]
    if not items:
        return list(DealType)
    unknown = [t for t in items if t not in names]
    if unknown:
        raise ValueError(f"알 수 없는 거래 유형: {unknown}")
    return list(dict.fromkeys(names[t] for t in items))


def select_regions(regions: Sequence[Region], text: str) -> list[Region]:
    """"서울 강남구,11650" 처럼 지역 이름이나 시군구 코드로 고릅니다. 빈 값이면 전부."""
    items = [t.strip() for t in text.split(",") if t.strip()]
    if not items:
        return list(regions)
    chosen = [r for r in regions if r.name in items or r.lawd_cd in items]
    found = {r.name for r in chosen} | {r.lawd_cd for r in chosen}
    unknown = [t for t in items if t not in found]
    if unknown:
        raise ValueError(f"설정에 없는 지역: {unknown}")
    return chosen
