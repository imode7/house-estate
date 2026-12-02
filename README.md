# house-estate: 아파트 가격 비교

내 아파트의 위치와 가격을 넣으면, **내 지역과 같거나 더 비싼 급지의 다른 지역들**에서 **그 가격보다 저렴한 아파트**를 찾아 줍니다. 매매·전세·월세를 각각 비교합니다.

- 실거래가: 국토교통부 아파트 매매·전월세 실거래가 API (공공데이터포털)
- 호가: 네이버 부동산에서 수집하거나, 사람이 확인한 호가를 CSV로 가져옵니다. 호가가 있으면 호가를 대표 가격으로 씁니다.

## 설치

macOS·Linux (uv 사용):

```bash
uv venv && uv pip install -e ".[dev]"
cp .env.example .env   # MOLIT_API_KEY 입력
```

Windows PowerShell (uv 없이):

```powershell
py -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env   # 메모장으로 열어 MOLIT_API_KEY 입력
```

Windows에서는 아래 명령의 `python`, `pytest`, `uvicorn` 을 `.venv\Scripts\python.exe -m pytest` 처럼 `.venv\Scripts\python.exe -m` 뒤에 붙여 실행합니다.

국토부 API 키는 [공공데이터포털](https://www.data.go.kr)에서 아래 두 API를 활용 신청한 뒤, 마이페이지의 **일반 인증키**를 `.env` 에 넣습니다. 두 API는 같은 키를 씁니다.
- 국토교통부_아파트 매매 실거래가 자료
- 국토교통부_아파트 전월세 실거래가 자료

키는 Encoding 형태(`%2B`, `%3D` 등이 들어 있음)와 Decoding 형태 중 무엇을 넣어도 됩니다. Encoding 형태는 프로그램이 디코딩해서 씁니다. 승인 직후에는 키가 반영되기까지 1~2시간 걸릴 수 있습니다.

## 급지 설정

`config/regions.yaml` 에 수도권 1~5급지를 적습니다. **숫자가 작을수록 비싼 급지**입니다. `lawd_cd` 는 법정동 코드 앞 5자리(시군구)입니다.

```yaml
tiers:
  - tier: 1
    note: 부자동네, 강남업무지구 접근성 30분 내
    regions:
      - {name: 서울 강남구, lawd_cd: "11680"}
      - {name: 과천시, lawd_cd: "41290"}
  - tier: 4
    regions:
      # 한 구를 여러 급지로 나눌 때는 법정동을 적습니다
      - name: 서울 은평구(녹번 아래)
        lawd_cd: "11380"
        dongs: [녹번동, 응암동, 역촌동, 신사동, 증산동, 수색동]
rent_conversion_rate: 0.05   # 월세 → 환산보증금 전환율
lookback_months: 6           # 최근 몇 개월 데이터로 비교할지
```

- 같은 `lawd_cd` 를 여러 번 쓰면 모든 항목에 `dongs` 를 적어야 하고, 어느 항목에도 없는 법정동은 검색에서 빠집니다.
- 기본 설정은 서울 25개 구와 경기 10개 시·구입니다. 은평은 녹번 아래(4급지)와 위(5급지)로 나눴습니다.
- 관악은 원래 2호선 위(4급지)와 아래(5급지)로 나뉘지만, 법정동(봉천동·신림동·남현동)으로는 나눌 수 없어 구 전체를 4급지로 뒀습니다.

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

### 네이버 부동산 호가 수집

> 네이버는 부동산 API를 공식 제공하지 않습니다. 이 기능은 웹사이트가 내부적으로 쓰는 API를 호출하므로 응답 구조나 차단 정책이 예고 없이 바뀔 수 있고, 네이버 이용약관과 충돌할 수 있습니다. **개인 조회 용도로만** 쓰고, 요청 간 딜레이(0.5초)를 줄이지 마세요. 호출 방식은 [naver-land-mcp](https://github.com/Seonh0/naver-land-mcp)(MIT)를 참고했습니다.

```bash
# 국토부 실거래가를 먼저 받아 두어야 단지를 짝지을 수 있습니다
python -m house_estate.ingest naver                                  # 전체 지역, 매매·전세·월세
python -m house_estate.ingest naver --regions "서울 강남구,11650" --deal-types 매매
python -m house_estate.ingest naver --max-complexes 0                # 매물 있는 단지 전부 (오래 걸림)
```

- 지역마다 법정동 → 단지 → 매물 순서로 받습니다. 거래 유형마다 **매물이 많은 단지 25곳**(`--max-complexes`)까지 받으므로 나머지 단지는 실거래가로만 비교됩니다.
- 은평처럼 `dongs` 로 나눈 지역은 그 법정동만 받습니다.
- 지역마다 그 지역의 네이버 호가를 통째로 교체합니다. CSV로 넣은 호가는 따로 저장되어 지워지지 않습니다. 한 지역이 실패하면 그 지역의 기존 호가는 남겨 둡니다.
- 전체 지역 × 3개 거래 유형이면 수십 분 걸릴 수 있습니다. 하루 한 번 정도가 적당합니다.
- 대표 가격은 가장 낮은 호가라서, 실제보다 지나치게 싼 미끼 매물이 결과에 나올 수 있습니다. 결과의 참고 실거래가와 함께 보세요.

## 서버 실행

```bash
uvicorn --factory house_estate.api:create_app --app-dir src --reload
```

- 화면: http://localhost:8000/ (지역을 급지별로 묶어 보여 줌)
- API 문서: http://localhost:8000/docs
- `POST /api/search`
  ```json
  {"region": "서울 마포구", "deal_type": "sale", "price": 150000}
  {"region": "서울 마포구", "deal_type": "monthly", "deposit": 10000, "monthly_rent": 200}
  {"region": "서울 마포구", "deal_type": "sale", "complex_id": "...", "area_m2": 84}
  ```

## 비교 규칙

- 대상 지역: 입력 지역과 같은 급지이거나 더 비싼 급지인 다른 지역 (입력 지역 자신은 제외)
  - 예: 서울 마포구(2급지) → 1급지 전체와 성동·광진·양천·분당
- 같은 거래 유형끼리만, 단지의 평형(전용면적 반올림)별로 비교
- 비교 금액: 매매가 / 전세 보증금 / 월세는 환산보증금(보증금 + 월세 × 12 ÷ 전환율)
- 대표 가격: ① 가장 낮은 호가 → ② 없으면 가장 최근 실거래. 다른 출처 가격은 참고로 함께 보여 줌
- 입력 금액보다 **엄격히 낮은** 것만 결과에 포함. 비싼 급지 먼저, 같은 급지 안에서는 입력 금액에 가까운 순
- `complex_id` 만 주면 그 단지의 대표 가격을 기준 금액으로 씀 (평형이 여러 개면 `area_m2` 필요)

## 개발

```bash
ruff check . && mypy && pytest     # 실제 API 호출 테스트는 제외됨
pytest -m live -rs                 # 실제 국토부 API(.env 의 키)와 네이버 부동산 확인 (한국 IP에서 실행)
pytest -m live -rs -k naver        # 네이버만
```
