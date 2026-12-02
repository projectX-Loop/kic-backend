# KIC API 명세 및 단계별 도입

[#5](https://github.com/projectX-Loop/kic-backend/issues/5)에서 PostgreSQL 16의 1단계 문서 스키마와 FastAPI 문서 접수·열람을 구현한다. 현재 `GET /health`와 1단계 문서 API를 실행할 수 있다. 공개 OPERF 텍스트 PDF 한 판본에서 펀드 한 건의 TVPI를 검증하고, 보고서에서 근거를 열 수 있게 하는 2~3단계 계약은 [후속 구현 #2](https://github.com/projectX-Loop/kic-backend/issues/2)의 기준이다.

## 스키마 적용

| 단계 | 선행 단계 | 적용 범위와 완료 기준 |
| --- | --- | --- |
| 1. 문서 판본과 원문 위치 | 없음 | [실행 SQL](../db/001_documents.sql)을 새 전용 DB에 한 번 적용한다. `input_file`에 계열·판본 ID·바이트·SHA-256을, `source_block`에 판본별 페이지·위치·원문을 저장한다. 같은 계열·해시는 한 행으로 유지하고, 같은 PDF를 다른 계열에 등록하면 별도 판본 ID를 부여한다. |
| 2. 관측값과 검증 | 1 | 관측값·근거·검증 결과·실제 입력을 한 트랜잭션으로 저장한다. `validation_result.request_id`를 유일하게 두고 요청의 `file_id`, `fund_key`, 기대 기준일을 비교한다. 검증 결과에서 공시값과 실제 분모의 셀·열·단위까지 같은 판본으로 역추적한다. |
| 3. 보고서와 검토 | 1, 2 | `report.request_id`를 유일하게 두고 `template_code`, `validation_id`를 비교한다. 선택한 검증 결과·입력 파일·첫 판본·절·인용을 함께 발행하고, 검토 대기 판본만 조건부 UPDATE로 승인 또는 반려한다. |
| 4. 검색 | 1 | 판본·펀드 범위를 서버에서 고정한 LangGraph 읽기 전용 도구에 청크를 연결한다. 청크를 교체해도 보고서 인용은 원문 근거 ID로 계속 열려야 한다. |
| 5. 정정과 실행 이력 | 1, 2, 3 | 정정 전후 근거·영향받은 절과 실행 시도를 기록한다. 새 결과 판본을 기존 승인본에 연결하고 기존 원본과 인용을 보존한다. |

[단계 2~5 검토 SQL](sql/kic_erd_draft.sql)은 실제 1단계 마이그레이션을 불러오고, 선택한 단계의 DDL과 합성 제약 검사를 한 트랜잭션에서 실행한 뒤 롤백한다. 설치와 검증은 각각 빈 전용 DB에서 실행한다. 이미 설치된 DB에는 후속 마이그레이션만 순서대로 적용한다.

```sh
# 별도로 생성한 로컬 전용 DB의 예시 URL
export KIC_DATABASE_URL='postgresql://kic:local-example@127.0.0.1:5432/kic_dev'
export KIC_TEST_DATABASE_URL='postgresql://kic:local-example@127.0.0.1:5432/kic_test'
psql -X -1 -v ON_ERROR_STOP=1 "$KIC_DATABASE_URL" -f db/001_documents.sql
psql -X "$KIC_TEST_DATABASE_URL" -f docs/sql/kic_erd_draft.sql
```

선택 검증에는 아래 표에 나온 네 변수 값을 `-v stage2=off`와 같은 형식으로 지정한다. 생략한 변수의 기본값은 `on`이다.

| 적용 조합 | `stage2` | `stage3` | `stage4` | `stage5` | 기대 테이블 수 |
| --- | --- | --- | --- | --- | --- |
| 1 | off | off | off | off | 2 |
| 1+2 | on | off | off | off | 6 |
| 1+2+3 | on | on | off | off | 11 |
| 1+4 | off | off | on | off | 4 |
| 1+2+3+5 | on | on | off | on | 13 |
| 전체 | on | on | on | on | 15 |

첫 구현은 새 PostgreSQL 전용 DB에서 시작한다. 보존할 데이터가 확인되면 로컬 OPERF 프로토타입의 해시 기반 파일 ID와 보고서 판본을 새 ID에 매핑하고, 원본 해시와 인용 계보를 대조하는 이관을 별도로 진행한다.

## HTTP 공통 계약

- 아래 경로에는 모두 `/api/v1` 접두사가 붙는다. 로컬 시연은 루프백에서 합성·공개 PDF만 사용한다. 공유 배포 전에 업로드·원본 열람·검토 권한과 검토자 인증을 확정한다.
- 파일·근거·관측값·검증 ID는 양의 십진 문자열, 보고서·보고서 판본·요청 ID는 UUID 문자열이다. 클라이언트는 리소스 ID를 불투명 문자열로 취급한다. 날짜는 `YYYY-MM-DD`, 검토 시각은 UTC RFC 3339 문자열이다.
- 문서 접수는 계열·해시로, 검증과 보고서 생성은 각 작업의 `request_id`로 재시도한다. 신규 성공은 `201`, 기존 성공의 같은 입력 재요청은 같은 결과 ID와 `200`이다. 같은 요청 ID로 다른 입력을 보내면 `409`다. 동시 요청에서 하나의 결과만 저장되도록 유일 제약과 트랜잭션 잠금을 사용한다. 저장 전 실패는 롤백하며 같은 요청으로 재시도할 수 있다.
- 금융 수치는 JSON 십진 문자열로 표현한다. 알 수 없는 값은 `null`이다. 검증 API의 보류는 정상 검증 결과이며, 검토 API의 승인 여부는 수치 판정과 독립이다.

## 1단계 문서 API

- **`POST /documents`** — multipart 필드 `series_key`와 `file`을 받는다. 계열 키는 앞뒤 공백 제거 후 1~128자다. 20 MiB 이하의 암호화되지 않은 PDF를 받으며, 서버에서 페이지를 읽을 수 있는지 확인한다. 실제 바이트로 SHA-256을 계산해 저장한다. 최초 접수와 재접수는 상태만 다르고 같은 형태의 응답을 반환한다. 저장한 판본의 계열, 해시, 원본 바이트는 고정한다.
- **`GET /documents/{file_id}`** — 파일 ID, 계열, 해시, 기준일을 반환한다. 기준일 확인 전에는 `null`이다.
- **`GET /documents/{file_id}/content`** — `200 application/pdf`로 해당 판본의 원본 바이트를 반환한다. 클라이언트는 근거의 1부터 세는 페이지 번호로 이동한다.

DB 트리거가 판본과 원문 블록의 변경·삭제를 막는다. 파일 기준일은 확인 후 `NULL`에서 날짜로 한 번 기록할 수 있다. 정정은 같은 계열의 이전 판본을 참조하는 새 행으로 기록한다.

```sh
curl -F 'series_key=operf-pe' -F 'file=@portfolio.pdf;type=application/pdf' \
  http://127.0.0.1:8000/api/v1/documents
```

합성 ID와 해시를 사용한 접수 응답 및 메타데이터 응답 예시다.

```json
{"file_id":"1","sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"}
```

```json
{"file_id":"1","series_key":"operf-pe","sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef","as_of_date":null}
```

## 2단계 검증과 근거 API

- **`POST /validations`** — `request_id`, `file_id`, `fund_key`, 기대 `as_of_date`를 받는다. 예시 요청은 `{"request_id":"942599cf-ea14-4d42-bae5-4092d567f7b8","file_id":"1","fund_key":"Synthetic Fund","as_of_date":"2026-03-31"}`, 성공 응답은 `{"validation_id":"10"}`이다.
- **`GET /validations/{validation_id}`** — `200`으로 아래 구조를 반환한다. `inputs`에는 실제 계산에 사용한 역할과 공시 대조에 사용한 `disclosed` 관측값만 포함한다. 계산 보류 결과도 확인한 입력을 보존하며 확인된 입력이 없으면 빈 배열이다. 차이는 재계산값에서 공시값을 뺀 값이다.
- **`GET /documents/{file_id}/evidence/{evidence_id}`** — `200`으로 `file_id`, `evidence_id`, `page`, `locator`, `kind`, `raw_text`를 반환한다. 예시 응답은 `{"file_id":"1","evidence_id":"31","page":1,"locator":"Synthetic Fund / Total Capital Contributed","kind":"cell","raw_text":"$10.0"}`이다. 지정한 파일에 속하지 않는 근거는 `404`다.

계산 상태는 `computed` 또는 `held`다. 필수 금액 누락, 납입액 0, 기준·통화·배율 불일치, 확인된 기준일과 기대 기준일 불일치 시 계산을 보류한다. 계산 완료 후에도 허용오차와 반올림 정책이 정해지기까지 `outcome`은 `held`다. 공시 배수 누락 시 재계산값은 제공하고 차이는 `null`로 반환한다. 보류 사유는 `reason_code`와 사람이 읽을 수 있는 `reason`을 함께 제공한다. `match`와 `mismatch`는 판정 정책 도입 시 사용한다.

합성 검증 조회 응답 예시다.

```json
{
  "validation_id": "10",
  "file_id": "1",
  "fund_key": "Synthetic Fund",
  "expected_as_of_date": "2026-03-31",
  "as_of_date": "2026-03-31",
  "basis": "net_of_fees",
  "rule_code": "TVPI",
  "rule_version": "1",
  "calculation_status": "held",
  "outcome": "held",
  "reason_code": "MISSING_INPUT",
  "reason": "누적 분배액과 잔존가치 누락",
  "disclosed_value": null,
  "computed_value": null,
  "difference": null,
  "inputs": [
    {
      "role": "contributed",
      "observation_id": "21",
      "raw_value": "$10.0",
      "value": "10000000",
      "unit": "money",
      "currency": "USD",
      "scale": "1000000",
      "evidence": [
        {"role":"VALUE","evidence_id":"31","page":1,"locator":"Synthetic Fund / Total Capital Contributed"},
        {"role":"COLUMN","evidence_id":"32","page":1,"locator":"header / Total Capital Contributed"},
        {"role":"UNIT","evidence_id":"33","page":1,"locator":"table / unit"}
      ]
    }
  ]
}
```

검증 사유 코드는 `MISSING_INPUT`, `ZERO_CONTRIBUTION`, `SCOPE_MISMATCH`, `CURRENCY_MISMATCH`, `INVALID_SCALE`, `INVALID_INPUT`, `DISCLOSED_VALUE_MISSING`, `COMPARISON_POLICY_PENDING`으로 시작한다. 보고서 검토 화면은 원문 근거 API로 해당 셀의 텍스트를 읽는다.

## 3단계 보고서 API

- **`POST /reports`** — `request_id`, `template_code`(`tvpi`), `validation_id`를 받는다. 신규 요청은 1번 판본을 `waiting_review`로 발행한다. 성공 응답은 `{"report_id":"a5305970-4c7a-4b15-889b-44189190c1b9","report_version_id":"d83453dc-ccc3-4392-a8d3-45f4e6d46acc"}` 형태다.
- **`GET /reports/{report_id}/versions/{version_id}`** — `200`으로 위 두 ID, `version_no`, `validation_id`, `input_file_ids`, `status`, `reviewed_by`, `reviewed_at`, `review_note`와 `sections`를 반환한다. 각 절에는 `section_key`, `body`, `references`를 담고, 검증 인용은 `{"file_id":"1","validation_id":"10"}`, 직접 인용은 `{"file_id":"1","evidence_id":"31","quoted_text":"$10.0"}` 형태다. 미검토 판본의 검토자·시각·메모는 `null`이다.
- **`POST /reports/{report_id}/versions/{version_id}/review`** — 예시 요청은 `{"decision":"rejected","note":"누락된 행을 확인해 주세요."}`다. `decision`은 `approved` 또는 `rejected`이며 반려에는 공백이 아닌 메모가 필요하다. 승인 메모는 선택이다. 성공 시 `200`과 판본 조회와 같은 형태를 반환한다. 로컬 시연에서는 서버의 고정 검토자 ID `local-reviewer`를 기록한다. 이미 승인·반려된 판본에 다시 요청하면 `409`다.

## 오류 응답

본문은 `{"code":"RESOURCE_NOT_FOUND","message":"지정한 근거를 찾을 수 없습니다."}` 형태다. FastAPI 요청 검증 오류도 이 형태로 매핑한다.

| HTTP | 코드 | 조건 |
| --- | --- | --- |
| 400 | `INVALID_REQUEST` | multipart 본문을 해석할 수 없음 |
| 404 | `RESOURCE_NOT_FOUND` | ID가 없거나 요청한 상위 파일·보고서에 속하지 않음 |
| 409 | `REQUEST_CONFLICT` | 같은 작업의 요청 ID를 다른 입력으로 재사용 |
| 409 | `REVIEW_FINALIZED` | 최종 검토 상태의 판본을 다시 검토 |
| 413 | `FILE_TOO_LARGE` | PDF 바이트 수가 20 MiB 초과 |
| 422 | `INVALID_REQUEST` | 필드 누락이나 형식 오류, 지원하지 않는 템플릿, 반려 메모 누락 |
| 422 | `INVALID_PDF` / `UNSUPPORTED_DOCUMENT` | PDF로 읽을 수 없음 / OPERF 표·대상 행·단위·산출 기준을 식별할 수 없음 |
| 500 | `INTERNAL_ERROR` | DB 쿼리·트랜잭션 또는 보고서 발행 실패 |
| 503 | `DATABASE_UNAVAILABLE` | DB 미설정 또는 연결 실패 |

## FastAPI 연결과 검증 이관

1. **문서.** `app.main:app`의 문서 라우터가 Psycopg 저장소를 사용한다. OpenAPI에서 응답 모델과 오류 코드를 확인할 수 있다. 중복·동시 접수, 입력 한도, 원본 다운로드의 SHA-256 재현을 `tests/test_documents.py`에서 확인한다.
2. **검증:** 로컬 OPERF 추출·순수 `Decimal` 계산을 재사용하고 2단계 마이그레이션 적용 후 검증·근거 라우터를 등록한다. 합성 사례로 누락·0·기준 불일치와 재시도·충돌·롤백·판본 혼입을 확인한다. 공개 OPERF 2026년 1분기 표본에서는 분모가 1쪽 `Total Capital Contributed` 셀과 단위 머리글을 가리키고, 공시 `1.30x`(API 계산용 값 `"1.30"`), 재계산 `1.304`, 차이 `0.004`, 판정 보류를 확인한다.
3. **보고서:** 3단계 마이그레이션과 함께 보고서 라우터를 등록한다. 첫 인수는 검증 결과와 고정 근거 조회로 수행한다. 요청 재사용, 발행 실패 후 재시도, 다른 보고서 판본에 대한 `404`, 동시 승인·반려에서 한 요청만 성공하는지 검증한다.
4. **후속:** 검색은 내부 도구로 도입한다. 정정은 기준 승인본과 정정 파일을 받는 계약을 후속 단계에서 확정한다. 처리를 동기에서 비동기로 전환할 때 `202`, 작업 ID, 실행 상태 조회를 함께 설계한다.

각 단계에서 기존 `GET /health`와 해당 단계 통합 테스트를 실행한다. 구현 인수 때 새 체크아웃에서 설치·시작·전체 테스트·wheel 빌드를 검증하고 실행 SQL이 wheel에 포함되는지 확인한다.
