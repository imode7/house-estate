# house-estate: 아파트 가격 비교

내 아파트의 위치와 가격을 넣으면, **설정해 둔 더 비싼 지역들**에서 **그 가격보다 저렴한 아파트**를 찾아 줍니다. 매매·전세·월세를 각각 비교합니다.

- 실거래가: 국토교통부 아파트 매매·전월세 실거래가 API (공공데이터포털)
- 호가: 사람이 확인한 호가를 CSV로 가져옵니다. 호가가 있으면 호가를 대표 가격으로 씁니다.
  - 네이버 부동산은 공식 API가 없고 `robots.txt` 가 자동 수집을 막고 있어 크롤링하지 않습니다.

## 설치

```bash
uv venv && uv pip install -e ".[dev]"
cp .env.example .env   # MOLIT_API_KEY 입력
```

국토부 API 키는 [공공데이터포털](https://www.data.go.kr)에서 아래 두 API를 활용 신청한 뒤, 마이페이지의 **일반 인증키(Decoding)** 값을 넣습니다.
- 국토교통부_아파트 매매 실거래가 자료
- 국토교통부_아파트 전월세 실거래가 자료

## 지역 순위 설정

`config/regions.yaml` 에서 **위에 있을수록 비싼 지역**으로 순서를 적습니다. `lawd_cd` 는 법정동 코드 앞 5자리(시군구)입니다.

```yaml
regions:
  - {name: 서울 강남구, lawd_cd: "11680"}
  - {name: 서울 서초구, lawd_cd: "11650"}
rent_conversion_rate: 0.05   # 월세 → 환산보증금 전환율
lookback_months: 6           # 최근 몇 개월 데이터로 비교할지
```

## 데이터 수집

```bash
# 설정된 모든 지역의 최근 lookback_months 개월 실거래가 (하루 한 번 cron 권장)
python -m house_estate.ingest molit
python -m house_estate.ingest molit --months 3 --regions 11680,11650 --force

# 호가 CSV 가져오기 (지역별로 통째로 교체)
python -m house_estate.ingest asks data/asks.csv
python -m house_estate.ingest status
```

- 최근 2개월은 신고 지연(계약 후 최대 30일) 때문에 매번 다시 받습니다.
- 해제(취소)된 거래는 제외합니다.

호가 CSV 형식 (금액은 만원, `deal_type` 은 매매/전세/월세):

```csv
lawd_cd,dong,complex_name,deal_type,area_m2,floor,price,deposit,monthly_rent,checked_date
11680,대치동,래미안대치팰리스,매매,84.97,12,330000,,,2026-11-20
11680,대치동,은마,월세,76.79,,,10000,200,2026-11-20
```

가져올 때 국토부 단지와 이름으로 짝짓고 **매칭률**과 미매칭 행을 출력합니다. 짝을 못 찾은 행은 건너뛰며, `--allow-new` 를 주면 새 단지로 추가합니다.

## 서버 실행

```bash
uvicorn --factory house_estate.api:create_app --app-dir src --reload
```

- 화면: http://localhost:8000/
- API 문서: http://localhost:8000/docs
- `POST /api/search`
  ```json
  {"region_lawd_cd": "11440", "deal_type": "sale", "price": 150000}
  {"region_lawd_cd": "11440", "deal_type": "monthly", "deposit": 10000, "monthly_rent": 200}
  {"region_lawd_cd": "11440", "deal_type": "sale", "complex_id": "...", "area_m2": 84}
  ```

## 비교 규칙

- 대상 지역: 설정 순위에서 입력 지역보다 위에 있는 모든 지역
- 같은 거래 유형끼리만, 단지의 평형(전용면적 반올림)별로 비교
- 비교 금액: 매매가 / 전세 보증금 / 월세는 환산보증금(보증금 + 월세 × 12 ÷ 전환율)
- 대표 가격: ① 가장 낮은 호가 → ② 없으면 가장 최근 실거래. 다른 출처 가격은 참고로 함께 보여 줌
- 입력 금액보다 **엄격히 낮은** 것만 결과에 포함. 비싼 지역 먼저, 같은 지역 안에서는 입력 금액에 가까운 순
- `complex_id` 만 주면 그 단지의 대표 가격을 기준 금액으로 씀 (평형이 여러 개면 `area_m2` 필요)

## 개발

```bash
ruff check . && mypy && pytest     # 실제 API 호출 테스트는 제외됨
MOLIT_API_KEY=... pytest -m live   # 실제 국토부 API 스키마 확인 (한국 IP에서 실행)
```
