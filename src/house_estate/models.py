"""도메인 모델. 금액은 모두 만원 단위 정수입니다."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, Field, model_validator


class DealType(StrEnum):
    SALE = "sale"  # 매매
    JEONSE = "jeonse"  # 전세
    MONTHLY = "monthly"  # 월세


DEAL_TYPE_LABELS: dict[DealType, str] = {
    DealType.SALE: "매매",
    DealType.JEONSE: "전세",
    DealType.MONTHLY: "월세",
}


class PriceSourceKind(StrEnum):
    MOLIT_DEAL = "molit_deal"  # 국토부 실거래
    ASK = "ask"  # 호가 (네이버 부동산 등에서 확인해 CSV로 가져온 값)


class Complex(BaseModel):
    """아파트 단지."""

    id: str
    name: str
    lawd_cd: str
    dong: str = ""
    jibun: str = ""
    build_year: int | None = None


class PriceRecord(BaseModel):
    """한 건의 거래 또는 호가."""

    complex_id: str
    deal_type: DealType
    source: PriceSourceKind
    area_m2: float = Field(gt=0)
    floor: int | None = None
    deal_date: date
    price: int | None = Field(default=None, ge=0)  # 매매가
    deposit: int | None = Field(default=None, ge=0)  # 보증금 (전세·월세)
    monthly_rent: int | None = Field(default=None, ge=0)  # 월세

    @model_validator(mode="after")
    def _check_amounts(self) -> PriceRecord:
        if self.deal_type is DealType.SALE and self.price is None:
            raise ValueError("매매 기록에는 price가 필요합니다")
        if self.deal_type is DealType.JEONSE and self.deposit is None:
            raise ValueError("전세 기록에는 deposit이 필요합니다")
        if self.deal_type is DealType.MONTHLY and (
            self.deposit is None or not self.monthly_rent
        ):
            raise ValueError("월세 기록에는 deposit과 0보다 큰 monthly_rent가 필요합니다")
        return self


def comparable_amount(
    deal_type: DealType,
    *,
    price: int | None = None,
    deposit: int | None = None,
    monthly_rent: int | None = None,
    rent_conversion_rate: float,
) -> int:
    """거래 유형별로 서로 비교할 수 있는 금액(만원)을 돌려줍니다.

    - 매매: 매매가
    - 전세: 보증금
    - 월세: 환산보증금 = 보증금 + 월세 × 12 ÷ 전환율
    """
    if deal_type is DealType.SALE:
        if price is None:
            raise ValueError("매매는 price가 필요합니다")
        return price
    if deposit is None:
        raise ValueError("전세·월세는 deposit이 필요합니다")
    if deal_type is DealType.JEONSE:
        return deposit
    if monthly_rent is None:
        raise ValueError("월세는 monthly_rent가 필요합니다")
    return deposit + round(monthly_rent * 12 / rent_conversion_rate)


def record_amount(record: PriceRecord, rent_conversion_rate: float) -> int:
    return comparable_amount(
        record.deal_type,
        price=record.price,
        deposit=record.deposit,
        monthly_rent=record.monthly_rent,
        rent_conversion_rate=rent_conversion_rate,
    )


class SearchRequest(BaseModel):
    """가격 비교 검색 요청.

    금액을 직접 주거나, complex_id(기준 단지)만 주면 그 단지의 대표 가격을 기준으로 씁니다.
    """

    region: str = Field(min_length=1)  # 설정 파일의 지역 이름 (예: "서울 마포구")
    deal_type: DealType
    price: int | None = Field(default=None, ge=0)
    deposit: int | None = Field(default=None, ge=0)
    monthly_rent: int | None = Field(default=None, ge=0)
    complex_id: str | None = None
    area_m2: float | None = Field(default=None, gt=0)
    area_tolerance: float = Field(default=0.1, ge=0, le=1)

    @model_validator(mode="after")
    def _check_amounts(self) -> SearchRequest:
        if self.complex_id is not None:
            return self
        if self.deal_type is DealType.SALE and self.price is None:
            raise ValueError("매매 검색에는 price 또는 complex_id가 필요합니다")
        if self.deal_type is DealType.JEONSE and self.deposit is None:
            raise ValueError("전세 검색에는 deposit 또는 complex_id가 필요합니다")
        if self.deal_type is DealType.MONTHLY and (
            self.deposit is None or self.monthly_rent is None
        ):
            raise ValueError("월세 검색에는 deposit과 monthly_rent 또는 complex_id가 필요합니다")
        return self


class PriceQuote(BaseModel):
    """결과에 보여 줄 가격 한 건."""

    source: PriceSourceKind
    amount: int  # 비교용 금액 (월세는 환산보증금)
    price: int | None = None
    deposit: int | None = None
    monthly_rent: int | None = None
    deal_date: date
    floor: int | None = None
    area_m2: float


class SearchResultItem(BaseModel):
    complex: Complex
    region_name: str
    region_tier: int  # 급지. 1이 가장 비쌈
    area_m2: float
    representative: PriceQuote  # 호가가 있으면 호가, 없으면 최근 실거래
    reference: PriceQuote | None = None  # 다른 출처의 가격 (참고용)
    cheaper_by: int  # 입력 금액 - 대표 금액 (만원)


class TargetRegion(BaseModel):
    name: str
    lawd_cd: str
    tier: int
    dongs: list[str] = Field(default_factory=list)


class SearchResponse(BaseModel):
    input_amount: int
    input_region: TargetRegion
    deal_type: DealType
    target_regions: list[TargetRegion]
    since: date
    amount_note: str
    results: list[SearchResultItem]
