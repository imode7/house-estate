# house-estate

아파트 가격 비교 서비스 (Python + FastAPI). 사용법은 README.md 참고.

## 작업 규칙

- 커밋과 푸시는 반드시 사용자 허락을 받은 뒤에 한다. 커밋 전에 바뀐 파일과 커밋 메시지를 먼저 보여 준다.
- 소스를 바꿀 때는 README.md 와 CLAUDE.md 도 함께 고쳐야 하는지 확인하고, 필요하면 같은 변경에 포함한다.
- 네이버 부동산 호가는 `sources/naver.py` 로만 수집한다. 비공식 내부 API라 개인 조회 용도로만 쓰고, 요청 간 딜레이(0.5초)를 줄이지 않는다.
- API 키 등 비밀값은 .env 에만 두고 커밋하지 않는다.

## 개발 명령

- 설치: `uv venv && uv pip install -e ".[dev]"`
- 검사: `ruff check . && mypy && pytest`
- 실제 API 확인: `pytest -m live -rs` (국토부는 .env 의 MOLIT_API_KEY 사용. 한국 IP에서만 동작하며, 이 클라우드 환경에서는 data.go.kr 과 네이버 접속이 막혀 있다)
- 사용자는 Windows PowerShell 을 쓴다. 사용자에게 줄 명령은 PowerShell 기준으로 쓰고, `.venv\Scripts\python.exe -m ...` 형태로 쓴다.
- 서버: `uvicorn --factory house_estate.api:create_app --app-dir src --reload`

## 구조

- `src/house_estate/search.py`: 핵심 비교 로직. I/O 없는 순수 함수이며, 바꿀 때는 tests/unit/test_search.py 부터 고친다.
- `src/house_estate/sources/`: 데이터 소스 (molit.py 국토부, naver.py 네이버 호가, ask_csv.py 호가 CSV와 공통 단지 매칭). 네이버 호가는 `naver:<지역 이름>`, CSV 호가는 `ask:<지역 코드>` 배치로 따로 저장한다.
- `config/regions.yaml`: 수도권 1~5급지 (숫자가 작을수록 비쌈). 검색 대상은 입력 지역과 같거나 더 비싼 급지의 다른 지역이다. 한 구를 나눌 때는 `dongs` 에 법정동을 적는다 (예: 은평구).
