# KIC API 목록 초안

첫 범위는 텍스트 OPERF PDF 한 판본과 펀드 한 건의 TVPI 검증이다. 접수한 PDF에서 보고서 초안을 만들고, 담당자가 인용한 셀을 열어 승인하거나 반려할 수 있어야 한다. 현재 HTTP로 동작하는 경로는 `GET /health`이며, 아래 KIC 경로와 응답은 ERD 단계별 개발 전에 검토할 제안이다.

## 첫 구현에 필요한 API

| ERD 단계 | 메서드와 경로 | 요청과 주요 응답 |
| --- | --- | --- |
| 1 | `POST /api/v1/documents` | PDF, `series_key`. 새 파일은 `201`, 같은 계열·해시 재접수는 기존 판본을 `200`으로 반환하는 안. 응답은 `file_id`, `sha256`. |
| 1 | `GET /api/v1/documents/{file_id}` | 파일 판본, 계열, 해시, 확인된 기준일을 조회. 추출 전 기준일은 `null`. |
| 1 | `GET /api/v1/documents/{file_id}/content` | 해당 판본의 원본 PDF를 반환. 보고서에서 찾은 페이지를 클라이언트가 연다. |
| 2 | `POST /api/v1/validations` | `request_id`, `file_id`, `fund_key`, 기대 `as_of_date`. 지원 PDF의 관측값을 추출하고 TVPI 검증 결과 ID를 반환. |
| 2 | `GET /api/v1/validations/{validation_id}` | 계산 상태, 대조 판정, 보류 사유, 공시값·재계산값·차이, 실제 입력 관측값 ID와 역할을 조회. 입력별 원문 근거 ID와 위치도 포함. |
| 2 | `GET /api/v1/documents/{file_id}/evidence/{evidence_id}` | 지정 판본의 근거 한 건에서 페이지·표 행·열 또는 절 위치와 원문을 반환. 다른 파일에 속하면 `404`. |
| 3 | `POST /api/v1/reports` | `request_id`, `template_code`, `validation_id`. 검증 결과의 입력 판본을 고정하고 `report_id`와 첫 `report_version_id`를 반환. |
| 3 | `GET /api/v1/reports/{report_id}/versions/{version_id}` | 본문, 절별 인용, 고정된 입력 판본, 검토 상태를 조회. 직접 인용은 원문 근거 ID, 검증 인용은 검증 결과 ID를 반환. |
| 3 | `POST /api/v1/reports/{report_id}/versions/{version_id}/review` | 승인 또는 반려와 검토 메모를 기록. 반려에는 사유가 필요하다. 검토자 신원 전달 방식은 인증 계약과 함께 확정한다. |

## 후속 단계

- **4단계 검색**은 LangGraph의 내부 읽기 전용 툴로 둔다. 문서 판본과 펀드 범위를 서버에서 고정하고, 검색 후보를 실제 인용에 사용할 때 원문 근거 ID를 저장한다.
- **5단계 정정**의 API 후보는 `POST /api/v1/reports/{report_id}/corrections`다. `request_id`, 기준 승인 판본 ID, 정정 파일 ID를 받고 영향받은 절과 결과 판본을 연결한다. 실행 상태 조회는 비동기 처리와 실행 ID 계약을 확정할 때 함께 정의한다.

## ERD 개발 전에 합의할 계약

- **식별과 재시도.** API에서 파일·검증 결과·논리 보고서·보고서 판본을 별도 식별자로 다룬다. 식별자는 클라이언트가 의미를 해석하지 않는 문자열로 제안한다. 쓰기 요청은 같은 `request_id`와 같은 입력이면 기존 결과를 반환하고, 같은 키에 입력이 다르면 `409`를 반환하는 안이다. ERD 초안의 `graph_run`은 5단계에 있으므로, 2~3단계에서 요청 ID와 결과 연결을 어디에 보존할지 각 ERD 단계 착수 전에 결정한다.
- **처리 방식.** 첫 지원 범위에서는 동기 응답을 초안으로 둔다. 장문 PDF나 보고서 작업을 비동기로 전환할 경우 접수 응답 `202`, 작업 ID, 상태 조회를 함께 설계한다. 문서 판본 조회와 처리 실행 상태 조회는 각각의 수명을 따른다.
- **숫자와 상태.** 금융 수치는 JSON에서 십진 문자열로 제안하고 누락값은 `null`로 둔다. `계산 완료·판정 보류`는 조회 가능한 정상 결과다. 지원 양식 오류, 입력 누락, 존재하지 않는 ID, 이미 최종 검토된 판본의 재검토는 응답 상태와 오류 코드로 구분한다.
- **1단계 착수 전.** PDF 업로드 및 원본 접근 권한, 파일 크기 한도, 중복 판본 처리, 공개 ID를 리뷰한다. 2~3단계 착수 전에는 요청·응답 예시, 오류 표, 재시도와 검토 상태 전이를 OpenAPI 계약으로 구체화한다.

[ERD SQL 초안](sql/kic_erd_draft.sql) · [서비스 흐름과 인수 사례](service-overview.md)
