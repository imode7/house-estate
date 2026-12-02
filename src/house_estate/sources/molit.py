"""국토교통부 아파트 매매·전월세 실거래가 API (공공데이터포털 data.go.kr).

- 매매: RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade
- 전월세: RTMSDataSvcAptRent/getRTMSDataSvcAptRent
- 요청 변수: serviceKey, LAWD_CD(시군구 5자리), DEAL_YMD(YYYYMM), pageNo, numOfRows
- 금액 단위: 만원, "82,500" 처럼 쉼표가 들어 있음

serviceKey 는 포털의 일반 인증키를 씁니다. Encoding(%2B 등이 들어 있는 값)과 Decoding 값
어느 쪽을 넣어도 됩니다. Encoding 값은 디코딩해서 쓰고, URL 인코딩은 httpx가 합니다.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from urllib.parse import unquote

import httpx

from ..models import Complex, DealType, PriceRecord, PriceSourceKind
from .base import SourceRow, complex_id

BASE_URL = "https://apis.data.go.kr/1613000"
TRADE_URL = f"{BASE_URL}/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade"
RENT_URL = f"{BASE_URL}/RTMSDataSvcAptRent/getRTMSDataSvcAptRent"
SUCCESS_CODES = {"00", "000"}


class MolitApiError(RuntimeError):
    pass


def normalize_service_key(key: str) -> str:
    """Encoding 형태의 키(%2B, %2F, %3D 포함)를 Decoding 형태로 바꿉니다.

    Encoding 키를 그대로 보내면 한 번 더 인코딩되어 SERVICE_KEY_IS_NOT_REGISTERED_ERROR 가 납니다.
    Decoding 키에는 '%' 가 없으므로 그대로 돌려줍니다.
    """
    key = key.strip().strip('"').strip("'")
    return unquote(key) if "%" in key else key


_KEY_ERROR_HINT = (
    " (인증키를 확인하세요: 활용신청 승인 여부, 승인 직후라면 1~2시간 뒤 다시 시도,"
    " 매매·전월세 두 API 모두 신청했는지)"
)


@dataclass(frozen=True)
class MolitPage:
    rows: list[SourceRow]
    total_count: int
    page_no: int
    num_rows: int
    skipped: int  # 해제(취소)되었거나 값이 잘못돼 건너뛴 건수


def _text(item: ET.Element, tag: str) -> str:
    el = item.find(tag)
    return (el.text or "").strip() if el is not None else ""


def _amount(raw: str) -> int | None:
    raw = raw.replace(",", "").strip()
    return int(raw) if raw else None


def _int_or_none(raw: str) -> int | None:
    try:
        return int(raw)
    except ValueError:
        return None


def _check_header(root: ET.Element) -> None:
    # 게이트웨이 오류 (인증키 오류, 호출 한도 초과 등)는 형식이 다름
    if root.tag == "OpenAPI_ServiceResponse":
        err = (root.findtext(".//errMsg") or "").strip()
        auth = (root.findtext(".//returnAuthMsg") or "").strip()
        code = (root.findtext(".//returnReasonCode") or "?").strip()
        msg = " / ".join(m for m in (err, auth) if m) or "알 수 없음"
        hint = _KEY_ERROR_HINT if "SERVICE_KEY" in f"{err} {auth}" else ""
        raise MolitApiError(f"국토부 API 오류 {code}: {msg}{hint}")
    code = (root.findtext("header/resultCode") or "").strip()
    if code not in SUCCESS_CODES:
        msg = root.findtext("header/resultMsg") or "알 수 없음"
        raise MolitApiError(f"국토부 API 오류 {code or '?'}: {msg}")


def _complex(item: ET.Element, fallback_lawd: str) -> Complex:
    lawd = _text(item, "sggCd") or fallback_lawd
    dong = _text(item, "umdNm")
    name = _text(item, "aptNm")
    return Complex(
        id=complex_id(lawd, dong, name),
        name=name,
        lawd_cd=lawd,
        dong=dong,
        jibun=_text(item, "jibun"),
        build_year=_int_or_none(_text(item, "buildYear")),
    )


def _deal_date(item: ET.Element) -> date:
    return date(
        int(_text(item, "dealYear")), int(_text(item, "dealMonth")), int(_text(item, "dealDay"))
    )


def _parse(xml_text: str, lawd_cd: str, kind: str) -> MolitPage:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise MolitApiError(f"국토부 API 응답을 해석할 수 없습니다: {e}") from e
    _check_header(root)

    rows: list[SourceRow] = []
    skipped = 0
    for item in root.iterfind("body/items/item"):
        try:
            if kind == "trade":
                # cdealType 이 'O' 면 해제(취소)된 거래
                if _text(item, "cdealType"):
                    skipped += 1
                    continue
                record_kw: dict[str, object] = {
                    "deal_type": DealType.SALE,
                    "price": _amount(_text(item, "dealAmount")),
                }
            else:
                rent = _amount(_text(item, "monthlyRent")) or 0
                record_kw = {
                    "deal_type": DealType.MONTHLY if rent > 0 else DealType.JEONSE,
                    "deposit": _amount(_text(item, "deposit")),
                    "monthly_rent": rent,
                }
            cx = _complex(item, lawd_cd)
            record = PriceRecord.model_validate(
                {
                    "complex_id": cx.id,
                    "source": PriceSourceKind.MOLIT_DEAL,
                    "area_m2": float(_text(item, "excluUseAr")),
                    "floor": _int_or_none(_text(item, "floor")),
                    "deal_date": _deal_date(item),
                    **record_kw,
                }
            )
        except ValueError:
            skipped += 1
            continue
        rows.append(SourceRow(complex=cx, record=record))

    return MolitPage(
        rows=rows,
        total_count=int(root.findtext("body/totalCount") or 0),
        page_no=int(root.findtext("body/pageNo") or 1),
        num_rows=int(root.findtext("body/numOfRows") or len(rows)),
        skipped=skipped,
    )


def parse_trade_xml(xml_text: str, lawd_cd: str) -> MolitPage:
    return _parse(xml_text, lawd_cd, "trade")


def parse_rent_xml(xml_text: str, lawd_cd: str) -> MolitPage:
    return _parse(xml_text, lawd_cd, "rent")


class MolitClient:
    """매매와 전월세를 모두 가져오는 PriceSource 구현."""

    def __init__(
        self,
        service_key: str,
        http: httpx.Client | None = None,
        num_rows: int = 1000,
        max_pages: int = 50,
    ) -> None:
        self._key = normalize_service_key(service_key)
        self._http = http or httpx.Client(timeout=30)
        self._num_rows = num_rows
        self._max_pages = max_pages

    def _fetch_all(self, url: str, lawd_cd: str, year_month: str, kind: str) -> list[SourceRow]:
        rows: list[SourceRow] = []
        seen = 0
        for page_no in range(1, self._max_pages + 1):
            resp = self._http.get(
                url,
                params={
                    "serviceKey": self._key,
                    "LAWD_CD": lawd_cd,
                    "DEAL_YMD": year_month,
                    "pageNo": page_no,
                    "numOfRows": self._num_rows,
                },
            )
            if resp.status_code != 200:
                # 인증 오류는 403 과 함께 XML 본문으로 옵니다. 해석되면 그 메시지를 씁니다
                if "OpenAPI_ServiceResponse" in resp.text:
                    _parse(resp.text, lawd_cd, kind)
                raise MolitApiError(f"국토부 API HTTP {resp.status_code}: {resp.text[:200]}")
            page = _parse(resp.text, lawd_cd, kind)
            rows.extend(page.rows)
            seen += len(page.rows) + page.skipped
            if seen >= page.total_count or (len(page.rows) + page.skipped) == 0:
                return rows
        raise MolitApiError(f"페이지가 {self._max_pages}개를 넘습니다 ({lawd_cd} {year_month})")

    def fetch_trades(self, lawd_cd: str, year_month: str) -> list[SourceRow]:
        return self._fetch_all(TRADE_URL, lawd_cd, year_month, "trade")

    def fetch_rents(self, lawd_cd: str, year_month: str) -> list[SourceRow]:
        return self._fetch_all(RENT_URL, lawd_cd, year_month, "rent")

    def fetch_month(self, lawd_cd: str, year_month: str) -> list[SourceRow]:
        return self.fetch_trades(lawd_cd, year_month) + self.fetch_rents(lawd_cd, year_month)
