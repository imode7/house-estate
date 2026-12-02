"""실제 네이버 부동산 호출 확인. 내 PC(한국 IP)에서 수동으로 실행합니다.

    pytest -m live -rs -k naver

요청은 몇 번뿐이지만, 네이버 내부 API는 예고 없이 바뀌거나 막힐 수 있습니다.
"""

from datetime import date

import pytest

from house_estate.config import Region
from house_estate.models import DealType
from house_estate.sources.naver import NaverLandClient, crawl_region

pytestmark = pytest.mark.live


def test_live_naver_region_structure() -> None:
    client = NaverLandClient()
    dongs = client.dongs("11680")
    names = {d["cortarName"] for d in dongs}
    assert "대치동" in names, f"강남구 법정동 목록이 예상과 다릅니다: {sorted(names)[:5]}"


def test_live_naver_sale_asks() -> None:
    region = Region(name="서울 강남구", lawd_cd="11680", tier=1, dongs=["대치동"])
    crawl = crawl_region(NaverLandClient(), region, [DealType.SALE], max_complexes=1,
                         today=date.today())
    assert crawl.complexes_crawled == 1, crawl.errors
    assert crawl.asks, "가격·면적을 해석하지 못했습니다. 응답 필드가 바뀌었을 수 있습니다"
    ask = crawl.asks[0]
    assert ask.price and ask.price > 10_000
    assert 10 < ask.area_m2 < 300
