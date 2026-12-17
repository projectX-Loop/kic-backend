# OPERF 펀드 행 검색 비교

AD-02에서 지정한 문서 판본의 근거를 찾을 때 영문 펀드명과 질의 표현에 따라 정답 행 순위가 어떻게 달라지는지 확인한다. 2026년 1분기 표의 첫 9개 행, 고정 질의 5개, 상위 3개 결과를 세 방법에 공통으로 적용한다. 실험은 로컬 CLI에서 끝난다. 보고서 작성, 에이전트의 조회 강제 여부, 개별 열 선택 정확도는 평가 범위에서 제외한다.

## 저장소 루트에서 재현

Python 3.13과 uv 0.13.10 이상, PostgreSQL 16, psql을 사용한다. 벡터와 RRF에는 pgvector와 로컬 Ollama가 필요하다. 검증 환경은 Python 3.13.18, uv 0.13.15, Docker 29.2.0, PostgreSQL 16.14, psql 18.4, pgvector 0.8.2, Ollama 0.40.22다. [프로젝트 설치 안내](../../../README.md#로컬-실행) · [Docker](https://docs.docker.com/get-started/get-docker/) · [Ollama](https://ollama.com/download)

Docker와 Ollama를 시작한다. Ollama 앱을 사용하면 기본 서버가 실행된다. CLI만 사용하는 환경에서는 별도 터미널에서 `ollama serve`를 실행한다. 아래 DB는 루프백에만 포트를 공개하는 일회용 컨테이너다. 전용 접속값은 로컬 예시다.

```sh
uv sync --locked --extra postgres
ollama pull all-minilm:22m
docker run --detach --rm --name kic-operf-comparison \
  -e POSTGRES_USER=retrieval -e POSTGRES_PASSWORD=retrieval -e POSTGRES_DB=operf_retrieval \
  -p 127.0.0.1:55432:5432 \
  pgvector/pgvector@sha256:00ba258a66dac104fd5171074a0084462a64a1369d8513f3d0a634e2f24d15bc
export RETRIEVAL_DSN='postgresql://retrieval:retrieval@127.0.0.1:55432/operf_retrieval'
pg_isready -d "$RETRIEVAL_DSN"
```

`pg_isready`가 연결 가능 상태를 반환하면 전용 DB에 확장을 한 번 설치한다. PostgreSQL 기본 기능만 확인하려면 확장 설치와 모델 준비를 생략할 수 있다.

```sh
psql -X -v ON_ERROR_STOP=1 "$RETRIEVAL_DSN" -c 'CREATE EXTENSION IF NOT EXISTS vector'
exp_dir=retrieval/experiments/operf
uv run --locked --extra postgres python "$exp_dir/prepare.py"
run_dir="logs/retrieval/operf/$(date -u +%Y%m%dT%H%M%SZ)"
uv run --locked --extra postgres python "$exp_dir/run.py" search --out "$run_dir"
uv run --locked --extra postgres python "$exp_dir/run.py" evaluate --out "$run_dir"
cat "$run_dir/comparison.md"
```

처음 준비할 때 공개 PDF 두 건과 기존 OCR 결과를 `data/sources/`에 받고 이후 같은 파일을 재사용한다. 원본과 고정 입력의 SHA-256이 일치해야 한다. 캐시를 직접 준비할 때도 아래 링크의 파일명을 사용한다. 데이터는 세션 임시 테이블에 적재하며 연결을 닫으면 사라진다. 각 실행은 새 출력 디렉터리를 사용한다.

## 고정 입력과 평가 방식

- [1분기 PDF](https://www.oregon.gov/treasury/invested-for-oregon/Documents/Invested-for-OR-Performance-and-Holdings/2026/OPERF-Private-Equity-Portfolio-Quarter-1-2026.pdf#page=1)의 1쪽 1~9행을 [기존 OCR](https://raw.githubusercontent.com/projectX-Loop/kic-backend/a30db8ab6e7d2df8d0d77d9fe0561750958acdb9/extraction/tests/fixtures/operf_2026q1_p1_table_ocr.json)에서 가져온다. 3~6열에 빠진 달러 기호를 코드로 복원해 각 셀을 PDF 텍스트와 대조하고 `data/rows.json`으로 고정한다. [2분기 PDF](https://www.oregon.gov/treasury/invested-for-oregon/Documents/Invested-for-OR-Performance-and-Holdings/2026/OPERF-Private-Equity-Portfolio-Quarter-2-2026.pdf#page=1)의 1쪽 8행은 PDF 텍스트에서 읽어 `data/isolation_rows.json`으로 저장한다. 원본과 행 JSON은 로컬에만 둔다.
- 페이지, 표 머리글을 제외한 본문 행, 왼쪽부터 센 열은 모두 1부터 시작한다. 판본 공통 정보는 각 JSON의 최상위에 둔다. `(file_id, row_id)`로 한 행을 식별하고 2열 Partnership 원문으로 펀드를 구분한다. 헤더의 각주 번호를 제외한 8개 열 이름과 원문 문자열을 열 순서대로 공백으로 짝지어 ` | `로 연결한다. 금융 수치의 계산이나 변환은 수행하지 않는다.
- [질의](data/queries.json)는 정확한 이름, 유사 펀드의 구분, 열 이름, 바꿔 쓴 표현과 약어를 포함한다. [기대 위치](data/expected.json)는 원문을 대조해 미리 지정했다. 검색은 [파일 해시](data/checksums.json)를 기록하고 행·질의만 읽는다. 평가는 저장된 순위와 기대 위치의 판본·페이지·표·행·열을 대조한다. 전체 정답 순위와 상위 3개 포함 여부를 함께 표시한다.
- 전문 검색은 `simple` 설정에서 `plainto_tsquery`로 모든 단어가 맞는 행을 찾고 `ts_rank_cd` 내림차순으로 정렬한다. pgvector는 Ollama의 `all-minilm:22m` 모델로 같은 행과 질의를 384차원으로 인코딩한 뒤 코사인 거리 오름차순으로 전수 검색한다. 모델 다이제스트는 [search.py](search.py)에 고정했다.
- RRF는 각 목록에서 1부터 매긴 전체 순위로 `1 / (60 + 순위)`를 더한다. 목록에 없는 행의 해당 기여는 0이다. 세 방법 모두 동률은 행 ID 오름차순으로 정렬한다. 키워드 일치가 0건이면 벡터 순위가 그대로 반영된다.
- 본 비교를 저장한 후 2분기의 같은 펀드를 추가한다. 2분기 범위에서 해당 행을 찾을 수 있는지 확인하고 1분기 질의를 다시 실행한다. 모든 후보의 판본, 순서, 원문 위치와 점수를 최초 결과와 비교한다.

## 결과와 검사

`logs/retrieval/operf/<실행 시각>/`에 `manifest.json`(커밋·입력 해시·버전·설정), `search.jsonl`(전체 순위·상위 3개·점수·동률), `isolation.jsonl`(대조 행과 재조회 결과), `comparison.md`(발표용 비교표)를 저장한다. DB 연결·적재 실패는 `failure.json`에 남긴다. 확장 또는 임베딩이 준비되지 않으면 벡터와 RRF를 미실행으로 기록한다. 검색 오류는 실패로 표시한다. `evaluate`는 부분 결과도 표에 남기고 미완료 시 종료 코드 1을 반환한다.

독립 테스트는 합성 순위를 사용한다. `RETRIEVAL_DSN`을 지정하면 준비한 표본으로 실제 DB 검사도 실행한다. 문서 API 통합 테스트를 포함하려면 아래처럼 별도의 빈 테스트 DB를 한 번 만든다.

```sh
uv run --locked --extra postgres pytest tests/test_retrieval_operf.py
psql -X -v ON_ERROR_STOP=1 "$RETRIEVAL_DSN" -c 'CREATE DATABASE kic_test'
export KIC_TEST_DATABASE_URL='postgresql://retrieval:retrieval@127.0.0.1:55432/kic_test'
uv run --locked --extra postgres --extra reporting pytest
docker stop kic-operf-comparison
```

동일 표본을 한 번 비교한 결과는 이 문서와 모델·질의 조합에서 해석한다. 통합 검색의 일반적인 우위나 운영 검색 방식은 별도로 검증해야 한다.
