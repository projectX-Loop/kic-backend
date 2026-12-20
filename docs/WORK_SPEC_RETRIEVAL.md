# AD-02 로컬 검색 비교 실험 작업지시서

> 실험 구현 전에 작성한 작업지시서의 보관본이다. 본문의 기준 리비전, 경로, 실행 명령과 완료 기준은 작성 당시의 계획을 나타낸다. 현재 구현과 재현 절차는 [OPERF 펀드 행 검색 비교](../retrieval/experiments/operf/README.md)를 참조한다.

## 목표와 범위

지정 문서 판본에서 필요한 근거를 조회하는 AD-02에 사용할 검색 방식을 비교한다. 동일한 OPERF 판본, 펀드 행 집합, 질의, 출력 top-3를 사용해 PostgreSQL 전문 검색, pgvector 코사인 검색, 두 순위의 RRF 결합을 한 번씩 실행한다. 질의별로 어떤 근거가 올라오고 어디에서 누락되는지 원문과 함께 설명한다.

이번 문서는 검토용이다. 아래 구현·실행과 파일 추가는 검토 후 진행한다. 실험 범위에서 LLM + Plugin 대 LOOP Agent 비교, Fixed Retrieval 강제 호출 검증, 보고서 흐름 연동, 운영 청킹·검색 스키마와 마이그레이션을 제외한다. 요구서의 고정 JSON 활용, 지정 판본·원문 위치 반환, 실행 전 평가 기준 확정, 원본 기록 보존 원칙을 적용한다. [KIC 로컬 프로토타입 구현 요구서 §2–4, §6](https://chatgpt.com/space/page_cb4d88408df88191bd459eb9a6976108)

## 기준 리비전과 자료 현황

- 작성 기준은 체크아웃된 로컬 `develop`의 `1737489a0d550aedee9bb23eb087a22429d79b27`이다. 로컬에 기록된 `origin/develop`은 `6de4342`이며 두 커밋 앞선다. 이번 확인은 로컬 참조를 읽었다. 구현 시작 시 기준 커밋을 확인해 실행 로그에 남긴다.
- 작성 전 작업 트리에는 미추적 `db/001_documents.sql`이 있었다. 이 파일은 `origin/develop`에 추가된 같은 경로의 파일과 해시가 다르다. 기존 파일을 보존하고 현재 작업 트리에서 이를 덮어쓸 수 있는 브랜치 전환이나 갱신을 피한다. 이 SQL은 판본 해시와 `(file_id, page, locator)` 연결을 이해하는 참고 자료로 읽는다.
- 로컬 `develop`에서 `retrieval/`과 `extraction/`에는 각각 패키지 초기화 파일만 추적되어 있다. `samples/synthetic_tvpi.json`은 합성 검증 샘플이다. README의 BM25·한국어 토크나이저는 운영 방향으로 읽고 이번 전문 검색에는 PostgreSQL 내장 기능을 사용한다. [README](../README.md)
- `docs/api-draft.md`의 지정 판본 조회와 `docs/sql/kic_erd_draft.sql`의 `file_id` 기반 청크–근거 연결에서 판본 제한과 원문 추적 원칙을 가져온다. 실험 전용 행 테이블과 로컬 DB로 충분하다. [API 초안](api-draft.md) · [ERD 초안](sql/kic_erd_draft.sql)
- 로컬의 `origin/feat/extraction-table-extraction` 참조에는 OPERF 2026Q1 레이아웃·첫 페이지 OCR fixture가 있다. 인접 `../_materials/` 아래에는 2026Q1·2026Q2 OPERF PDF가 있다. fixture의 셀 값과 출처 일치는 구현 단계에서 확인한다.

## 원본과 평가 입력 고정

1. 기존 셀 추출 결과를 먼저 찾고, 원본 PDF 해시와 페이지·표·행·열이 확인된 행을 재사용한다. 위 fixture도 원본 대조를 거쳐 같은 조건을 만족할 때 사용한다. 사용할 결과가 없으면 공개 OPERF 원본의 펀드 행을 골라 고정 JSON으로 옮긴다. 2026Q1을 주 판본, 2026Q2를 격리 검사 후보로 삼고 실제 공개 원문 URL과 PDF를 대조해 확정한다. 주 판본에서 최소 세 펀드 행을 확보하고 평가 질의 결과를 보기 전에 행 집합을 고정한다.
2. 기록 하나는 펀드 한 행이다. 안정적인 행 ID, 문서 계열·판본 ID, 공개 PDF URL·SHA-256, 기준일, 펀드 ID·원문명, PDF 페이지(1부터), 표 식별자, 표 내 행 번호와 열 이름·순번을 저장한다. 행·열 번호의 세는 기준도 함께 남긴다. 각 셀은 원문 표기와 추출 상태를 보존하고 수동 전사 또는 수동 보정한 셀에 그 사실을 표시한다. 좌표는 실제 추출물이 제공하고 원문과 대조할 수 있을 때 보존한다. 금융 값을 별도로 정규화할 경우 십진 문자열과 통화·배율을 분리하고 누락은 `null`로 유지한다. 계산용 변환이 필요하면 Python `Decimal`과 PostgreSQL `NUMERIC`을 쓴다.
3. 펀드 원문명과 선택한 열 이름·원문 셀 텍스트를 고정 순서로 조합한 `search_text`를 세 방법에 동일하게 제공한다. 위치 메타데이터는 검색 결과에 붙인다. 실제 표 확인 후 정확한 펀드명, 축약명, 열 이름의 자연어 바꿔쓰기 등으로 질의 3~5개를 작성한다. 검색용 `queries.json`에는 질의 ID와 텍스트를, 평가 전용 `expected.json`에는 질의별 기대 판본·행 ID 및 페이지·표·행·열을 저장한다. 기대 위치는 원본 PDF에서 확인하며, 검색 단계와 임베딩 단계는 `expected.json`을 읽지 않는다.
4. 최초 평가 실행 전에 입력 파일 해시, 대상 판본, 검색 텍스트 생성 방식, 전문 검색 설정, 모델·리비전·차원, 코사인 거리, RRF 상수, 동률 규칙을 기록한다. 동일 실행 묶음에는 이를 고정한다. 질의의 구체적 문구와 정답 위치는 샘플 원문 확인 후 확정한다.

## 비교와 판본 격리

- **전문 검색**은 명시적으로 `simple` 설정을 사용해 `to_tsvector`와 `plainto_tsquery`로 일치 후보를 구하고 `ts_rank_cd` 내림차순으로 정렬한다. 일치 후보가 적으면 실제 반환 건수를 기록한다.
- **벡터 검색**은 동일한 행 텍스트와 질의 텍스트를 실제 임베딩 모델로 변환하고 pgvector의 코사인 거리 오름차순으로 정확 검색한다. 문서·질의 인코딩 규칙과 모델 버전, 벡터 차원, 준비 실패 사유를 기록한다. 주 판본의 행 일부만 임베딩되면 전체 벡터 비교를 보류한다.
- **RRF**는 같은 질의에서 위 두 검색의 전체 후보 순위를 사용한다. 소규모 고정 집합이므로 내부 후보에 별도 top-k 절단을 두지 않는다. 각 목록의 1부터 시작하는 순위에 대해 `1 / (60 + rank)`를 합산하고 목록에 없는 행의 기여는 0으로 둔다. 두 검색이 모두 수행된 질의에서만 결합한다. 세 방법 각각 상위 3건을 출력하고, 평가 단계에서 전체 순위 기준 첫 정답 순위와 top-3 포함 여부를 구한다. 정답 행이 후보에 없으면 `미검색`으로 기록한다.
- 각 정렬에 안정적인 행 ID 오름차순을 보조 키로 사용한다. 원래 점수·거리의 동률과 적용한 순서, RRF 구성 순위, 빈 결과, 오류를 원본 로그에 남긴다. 점수의 척도가 다른 세 방법은 질의별 순위와 정답 도달 여부로 비교한다.
- 모든 후보 조회와 원문 위치 연결에 판본 ID를 적용한 뒤 순위를 매긴다. 별도 격리 검사에서는 동일하거나 유사한 펀드명이 있는 다른 공개 판본 행과 그 실제 임베딩을 같은 로컬 DB에 추가한다. 각 방법에서 그 행이 다른 판본 범위로 조회 가능함을 확인한 뒤 주 판본을 다시 조회해 전체 후보·RRF 입력·최종 결과·원문 위치에 다른 판본이 없는지 확인한다. 주 판본 top-3 및 순서가 보조 판본 적재 전과 일치하는지도 확인한다. 검사용 판본 적재는 본 비교 결과에 포함하지 않는다.
- pgvector 확장이나 실제 임베딩 준비가 안 되면 전문 검색은 독립 실행하고 벡터·RRF와 해당 격리 검사를 `미실행`으로 표시한다. 실행을 시도한 뒤 오류가 난 경우는 `실패`와 오류 원문을 남긴다. 가짜 벡터 및 단일 목록 RRF로 성능을 평가하지 않는다.

## 검토 후 추가할 파일

모든 실험 입력과 코드는 `retrieval/experiments/operf/`에 둔다.

| 경로 (위 디렉터리 기준) | 내용 |
| --- | --- |
| `README.md` | 출처·사전 고정 조건, 확인한 도구·모델 버전, 설치·로컬 실행 명령, 전사 범위 |
| `data/rows.json` · `data/isolation_rows.json` | 주 판본과 격리 검사 판본의 고정 행·원문 위치 |
| `data/queries.json` · `data/expected.json` | 공통 질의와 별도의 평가용 기대 위치 |
| `sql/setup.sql` · `sql/vector.sql` · `sql/search.sql` | 로컬 행 저장, 선택적 pgvector 초기화, 방법별 검색과 RRF |
| `run.py` | 입력 고정 확인, 로컬 적재·검색·격리 검사, 저장된 결과의 평가와 비교표 생성 |

DB 접근에는 잠겨 있는 `postgres` extra의 Psycopg를 우선 사용한다. 실제 임베딩은 기존 로컬 모델 런타임을 먼저 확인하고, 로컬 HTTP 호출이 가능하면 Python 표준 라이브러리를 사용한다. 추가 런타임이 필요하면 실험에서 분리해 설치하고 버전을 기록한다. `pyproject.toml`·`uv.lock` 변경 없이 이 경로를 먼저 검증한다. `reporting/`, `extraction/`, `app/`, `db/`와 운영 계약 문서는 실험 파일 목록에서 제외한다.

## 로컬 재현 절차

아래는 구현할 CLI의 실행 계약이다. 구현 후 새 체크아웃에서 확인한 명령과 버전으로 실험 README를 완성한다. PostgreSQL 16의 별도 로컬 테스트 인스턴스를 사용한다. pgvector를 제공하는 로컬 인스턴스나 컨테이너가 있으면 실제 사용 버전과 시작 명령을 기록한다. `psql`·`uv`·`docker` 실행 파일의 존재만 확인했으며 DB와 모델의 준비 상태는 검증 전이다.

```sh
# 저장소 루트에서 실행. 아래 접속 정보는 로컬 실험용 예시다.
uv sync --locked --extra postgres
export RETRIEVAL_DSN='postgresql://retrieval:retrieval@127.0.0.1:55432/operf_retrieval'
psql "$RETRIEVAL_DSN" -X -v ON_ERROR_STOP=1 \
  -c 'SHOW server_version' \
  -c "SELECT name, default_version, installed_version FROM pg_available_extensions WHERE name = 'vector'"

exp_dir=retrieval/experiments/operf
run_dir="logs/retrieval/operf/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$run_dir"
uv run --locked --extra postgres python "$exp_dir/run.py" search \
  --rows "$exp_dir/data/rows.json" --queries "$exp_dir/data/queries.json" \
  --isolation-rows "$exp_dir/data/isolation_rows.json" --out "$run_dir" --top-k 3
uv run --locked --extra postgres python "$exp_dir/run.py" evaluate \
  --expected "$exp_dir/data/expected.json" --out "$run_dir"
```

`search`는 로컬 실험 DB에서만 SQL을 적용하고 실행별 독립 데이터 영역을 사용한다. 주 판본은 단일 판본인 `rows.json`에서 읽는다. 임베딩 런타임 접속값과 모델 식별자를 넘기는 방법은 선택한 런타임의 시작 명령과 함께 README에 적는다. 준비 검사와 오류를 기록하고 가능한 결과를 저장한 후 평가한다. `evaluate`는 저장된 결과와 기대 위치를 읽어 비교표를 만든다.

## 산출물과 완료 기준

| 경로 (`logs/retrieval/operf/<run-id>/` 기준) | 남길 내용 |
| --- | --- |
| `manifest.json` | 실행 커밋, 입력·기대값 해시, 원본 URL·PDF 해시, 후보 수, 명령과 환경·모델 버전, 정렬 설정 |
| `search.jsonl` · `isolation.jsonl` | 질의·방법별 전체 순위와 top-3, 행·판본·원문 위치, 원점수·동률, 구성 순위, 격리 검사 결과, 오류·미실행 사유 |
| `comparison.md` | 발표에 사용할 질의별 기대 원문 위치, 방법별 top-3와 원문 위치, 정답 순위·top-3 여부, 판본 격리 결과와 원본 로그 링크 |

- [ ] 출처와 행·열 위치를 확인한 실제 OPERF 행과 고정 질의 3~5개를 확보했고, 각 질의의 기대 위치를 실행 전에 별도로 확정했다.
- [ ] 질의마다 세 방법을 같은 조건으로 한 번씩 실행하여 빈 결과·동률·실패까지 기록했고, 주 판본과 다른 판본이 섞이지 않음을 별도 검사했다.
- [ ] 발표용 비교표에서 같은 질의의 결과와 원문을 대조할 수 있고 원본 로그 또는 PDF로 따라갈 수 있다. 차이와 동일 결과를 모두 적고 해석을 이 소규모 행 집합·질의·모델 설정에 한정한다.
- [ ] 벡터·RRF가 미실행이면 확인한 방법의 결과와 준비 차단 사유까지 인계한다. 세 방법의 비교 완료 표시는 실제 세 방법 실행과 격리 검사 결과가 확보된 뒤 사용한다.
