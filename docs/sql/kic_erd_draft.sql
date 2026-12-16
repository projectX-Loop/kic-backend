-- PostgreSQL 16 / psql. 전용 테스트 DB에서 실행하며 DDL과 합성 행을 모두 롤백한다.
-- 단계 1은 실제 마이그레이션을 불러온다. 단계 2~5는 후속 도입 검토안이다.
-- 기본값은 전체 적용 검증이다. 부분 검증의 변수 조합과 명령은 ../api-draft.md에 있다.
\set ON_ERROR_STOP on
\if :{?stage2}
\else
\set stage2 on
\endif
\if :{?stage3}
\else
\set stage3 on
\endif
\if :{?stage4}
\else
\set stage4 on
\endif
\if :{?stage5}
\else
\set stage5 on
\endif

BEGIN;

-- 단계 1 | PDF 접수와 원문 위치 | 선행 없음
\ir ../../db/001_documents.sql

\if :stage2
-- 단계 2 | 수치 추출과 TVPI 검증 | 단계 1 필요
CREATE TABLE kic.observation (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_id bigint NOT NULL REFERENCES kic.input_file,
    fund_key text NOT NULL,
    as_of_date date NOT NULL,
    basis text NOT NULL,
    metric_code text NOT NULL,
    raw_value text NOT NULL,
    value numeric NOT NULL,
    unit text NOT NULL,
    currency text,
    scale numeric NOT NULL CHECK (scale > 0),
    UNIQUE (file_id, id),
    UNIQUE (file_id, fund_key, as_of_date, basis, id)
);

CREATE TABLE kic.observation_evidence (
    observation_id bigint NOT NULL,
    file_id bigint NOT NULL,
    evidence_id bigint NOT NULL,
    role text NOT NULL,                      -- VALUE, COLUMN, UNIT, DEFINITION
    PRIMARY KEY (observation_id, role, evidence_id),
    FOREIGN KEY (file_id, observation_id) REFERENCES kic.observation (file_id, id),
    FOREIGN KEY (file_id, evidence_id) REFERENCES kic.source_block (file_id, id)
);

CREATE TABLE kic.validation_result (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_id uuid NOT NULL UNIQUE,
    expected_as_of_date date NOT NULL,
    file_id bigint NOT NULL REFERENCES kic.input_file,
    fund_key text NOT NULL,
    as_of_date date NOT NULL,
    basis text NOT NULL,
    rule_code text NOT NULL,
    rule_version text NOT NULL,
    computed_value numeric,                  -- 계산 보류 시 NULL
    difference numeric,                      -- 공시값과 비교할 수 있을 때만 기록
    outcome text NOT NULL CHECK (outcome IN ('held', 'match', 'mismatch')),
    reason_code text,
    reason text,
    CHECK (expected_as_of_date = as_of_date OR computed_value IS NULL),
    CHECK (computed_value IS NOT NULL OR difference IS NULL),
    CHECK (outcome = 'held' OR difference IS NOT NULL),
    CHECK (outcome <> 'held' OR (
        NULLIF(btrim(reason_code), '') IS NOT NULL AND NULLIF(btrim(reason), '') IS NOT NULL
    )),
    UNIQUE (file_id, id),
    UNIQUE (file_id, fund_key, as_of_date, basis, id)
);

CREATE TABLE kic.validation_input (
    result_id bigint NOT NULL,
    observation_id bigint NOT NULL,
    role text NOT NULL,                      -- contributed, distributed, residual, disclosed
    file_id bigint NOT NULL,
    fund_key text NOT NULL,
    as_of_date date NOT NULL,
    basis text NOT NULL,
    PRIMARY KEY (result_id, role),
    FOREIGN KEY (file_id, fund_key, as_of_date, basis, result_id)
        REFERENCES kic.validation_result (file_id, fund_key, as_of_date, basis, id),
    FOREIGN KEY (file_id, fund_key, as_of_date, basis, observation_id)
        REFERENCES kic.observation (file_id, fund_key, as_of_date, basis, id)
);
-- 수치 정렬·역할 선택·허용오차 정책은 검증 코드가 책임진다. 입력 0개인 보류 결과도 저장한다.

\endif

\if :stage3
-- 단계 3 | 보고서 판본·입력 고정·절 인용 | 단계 1~2 필요, 검색 엔진 없이 도입 가능
CREATE TABLE kic.report (
    id uuid PRIMARY KEY,
    request_id uuid NOT NULL UNIQUE,
    validation_file_id bigint NOT NULL,
    validation_id bigint NOT NULL,
    title text NOT NULL,
    template_code text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (validation_file_id, validation_id) REFERENCES kic.validation_result (file_id, id)
);

CREATE TABLE kic.report_version (
    id uuid PRIMARY KEY,
    report_id uuid NOT NULL REFERENCES kic.report,
    version_no integer NOT NULL CHECK (version_no > 0),
    base_version_id uuid,
    status text NOT NULL CHECK (status IN ('draft', 'waiting_review', 'approved', 'rejected')),
    reviewed_by text,
    reviewed_at timestamptz,
    review_note text,
    UNIQUE (report_id, version_no),
    UNIQUE (report_id, id),
    FOREIGN KEY (report_id, base_version_id) REFERENCES kic.report_version (report_id, id),
    CHECK (base_version_id IS DISTINCT FROM id),
    CHECK ((status IN ('approved','rejected')) = (reviewed_at IS NOT NULL)),
    CHECK ((reviewed_at IS NULL) = (reviewed_by IS NULL)),
    CHECK (status <> 'rejected' OR NULLIF(btrim(review_note), '') IS NOT NULL)
);

CREATE TABLE kic.report_input (
    version_id uuid REFERENCES kic.report_version,
    file_id bigint REFERENCES kic.input_file,
    PRIMARY KEY (version_id, file_id)
);

CREATE TABLE kic.report_section (
    version_id uuid REFERENCES kic.report_version,
    section_key text NOT NULL,
    body text NOT NULL,
    PRIMARY KEY (version_id, section_key)
);

CREATE TABLE kic.section_reference (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    version_id uuid NOT NULL,
    section_key text NOT NULL,
    file_id bigint NOT NULL,
    evidence_id bigint,
    validation_result_id bigint,
    quoted_text text,
    CHECK (num_nonnulls(evidence_id, validation_result_id) = 1),
    CHECK ((evidence_id IS NULL) = (quoted_text IS NULL)),
    FOREIGN KEY (version_id, section_key) REFERENCES kic.report_section,
    FOREIGN KEY (version_id, file_id) REFERENCES kic.report_input,
    FOREIGN KEY (file_id, evidence_id) REFERENCES kic.source_block (file_id, id),
    FOREIGN KEY (file_id, validation_result_id) REFERENCES kic.validation_result (file_id, id)
);
-- 제출 트랜잭션에서 첫 판본의 검증 결과와 입력 파일, 필수 절, 직접 인용 원문을 대조한 뒤 고정한다.
-- 검토는 WHERE status = 'waiting_review' 조건의 UPDATE 한 건으로 전이한다.

\endif

\if :stage4
-- 단계 4 | 읽기 전용 검색 툴의 청크·근거 | 단계 1 필요
CREATE TABLE kic.search_chunk (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_id bigint NOT NULL REFERENCES kic.input_file,
    fund_key text,                           -- 규정 문서처럼 펀드 범위가 없으면 NULL
    search_text text NOT NULL,
    index_config text NOT NULL,
    UNIQUE (file_id, id)
);

CREATE TABLE kic.chunk_evidence (
    file_id bigint NOT NULL,
    chunk_id bigint NOT NULL,
    evidence_id bigint NOT NULL,
    position integer NOT NULL CHECK (position >= 1),
    PRIMARY KEY (chunk_id, position),
    FOREIGN KEY (file_id, chunk_id) REFERENCES kic.search_chunk (file_id, id),
    FOREIGN KEY (file_id, evidence_id) REFERENCES kic.source_block (file_id, id)
);
-- 재청킹하면 이 단계의 레코드만 교체한다. 보고서 인용은 source_block을 가리킨다.

\endif

\if :stage5
-- 단계 5 | 정정 영향과 실행 이력 | 단계 1~3 필요
CREATE TABLE kic.correction_change (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    corrected_file_id bigint NOT NULL,
    previous_file_id bigint NOT NULL,
    change_kind text NOT NULL CHECK (change_kind IN ('added','modified','deleted')),
    match_status text NOT NULL CHECK (match_status IN ('confirmed','needs_review')),
    old_evidence_id bigint,
    new_evidence_id bigint,
    old_observation_id bigint,
    new_observation_id bigint,
    FOREIGN KEY (corrected_file_id, previous_file_id) REFERENCES kic.input_file (id, supersedes_file_id),
    FOREIGN KEY (previous_file_id, old_evidence_id) REFERENCES kic.source_block (file_id, id),
    FOREIGN KEY (corrected_file_id, new_evidence_id) REFERENCES kic.source_block (file_id, id),
    FOREIGN KEY (previous_file_id, old_observation_id) REFERENCES kic.observation (file_id, id),
    FOREIGN KEY (corrected_file_id, new_observation_id) REFERENCES kic.observation (file_id, id),
    CHECK ((num_nonnulls(old_evidence_id, new_evidence_id) > 0) <>
           (num_nonnulls(old_observation_id, new_observation_id) > 0)),
    CHECK ((change_kind <> 'added') = (num_nonnulls(old_evidence_id, old_observation_id) = 1)),
    CHECK ((change_kind <> 'deleted') = (num_nonnulls(new_evidence_id, new_observation_id) = 1))
);

CREATE TABLE kic.graph_run (
    id uuid PRIMARY KEY,                     -- 실행 시도마다 새 ID
    request_id uuid NOT NULL,                -- 같은 작성 요청을 재시도할 때 유지
    thread_id text NOT NULL,
    workflow text NOT NULL CHECK (workflow IN ('report','correction')),
    base_report_version_id uuid REFERENCES kic.report_version,
    corrected_file_id bigint REFERENCES kic.input_file,
    report_version_id uuid REFERENCES kic.report_version,
    status text NOT NULL,
    started_at timestamptz NOT NULL,
    finished_at timestamptz,
    error_summary text,
    CHECK (workflow <> 'correction' OR num_nonnulls(base_report_version_id, corrected_file_id) = 2),
    CHECK (finished_at IS NULL OR finished_at >= started_at)
);
-- 요청 단위 잠금과 결과 판본 재사용은 발행 트랜잭션에서 처리한다.
-- 영향 조회: old_evidence → 직접 인용 또는 observation_evidence → validation_input
-- → validation_result → section_reference. 기준 보고서 판본 안에서 절을 중복 제거한다.

\endif

-- 합성 사례. 선택한 단계의 제약만 검사한다.
DO $verify$
DECLARE
    original bytea := convert_to('synthetic original', 'UTF8');
    revision bytea := convert_to('synthetic revision', 'UTF8');
    original_hash text := encode(sha256(original), 'hex');
    revision_hash text := encode(sha256(revision), 'hex');
    f1 bigint;
    f2 bigint;
    cell bigint;
    other_cell bigint;
    obs bigint;
    result bigint;
    chunk bigint;
    validation_request uuid := gen_random_uuid();
    report_request uuid := gen_random_uuid();
    report_key uuid := gen_random_uuid();
    version_key uuid := gen_random_uuid();
BEGIN
    INSERT INTO kic.input_file(series_key, sha256, content)
        VALUES ('synthetic', original_hash, original) RETURNING id INTO f1;
    INSERT INTO kic.input_file(series_key, sha256, content, supersedes_file_id)
        VALUES ('synthetic', revision_hash, revision, f1) RETURNING id INTO f2;
    INSERT INTO kic.input_file(series_key, sha256, content)
        VALUES ('synthetic-other-series', original_hash, original);
    INSERT INTO kic.source_block(file_id, page, locator, kind, raw_text)
        VALUES (f1, 1, 'Synthetic Fund / Total Capital Contributed', 'cell', '$10.0') RETURNING id INTO cell;
    INSERT INTO kic.source_block(file_id, page, locator, kind, raw_text)
        VALUES (f2, 1, 'Synthetic Fund / Total Capital Contributed', 'cell', '$12.0') RETURNING id INTO other_cell;
    IF NOT EXISTS (SELECT FROM kic.input_file WHERE id = f1 AND as_of_date IS NULL AND content = original) THEN
        RAISE EXCEPTION '합성 원본 또는 접수 직후 기준일을 재현하지 못함';
    END IF;
    BEGIN
        INSERT INTO kic.input_file(series_key, sha256, content) VALUES ('synthetic', original_hash, original);
        RAISE EXCEPTION '같은 계열에 같은 해시가 중복 등록됨';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO kic.input_file(series_key, sha256, content) VALUES ('synthetic', original_hash, revision);
        RAISE EXCEPTION '원본 해시 불일치를 허용함';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO kic.input_file(series_key, sha256, content, supersedes_file_id)
            VALUES ('synthetic-other-series', revision_hash, revision, f1);
        RAISE EXCEPTION '다른 계열의 정정 대상 파일을 허용함';
    EXCEPTION WHEN foreign_key_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO kic.source_block(file_id, page, locator, kind, raw_text)
            VALUES (f1, 0, 'Synthetic Fund / Total Capital Contributed', 'cell', '$10.0');
        RAISE EXCEPTION '페이지 0을 허용함';
    EXCEPTION WHEN check_violation THEN NULL;
    END;

    IF to_regclass('kic.validation_result') IS NOT NULL THEN
        INSERT INTO kic.observation(file_id, fund_key, as_of_date, basis, metric_code, raw_value, value, unit, currency, scale)
            VALUES (f1, 'Synthetic Fund', '2026-03-31', 'net', 'contributed', '$10.0', 10000000, 'money', 'USD', 1000000)
            RETURNING id INTO obs;
        INSERT INTO kic.observation_evidence VALUES (obs, f1, cell, 'VALUE');
        INSERT INTO kic.validation_result(request_id, expected_as_of_date, file_id, fund_key, as_of_date,
                                          basis, rule_code, rule_version, outcome, reason_code, reason)
            VALUES (validation_request, '2026-03-31', f1, 'Synthetic Fund', '2026-03-31',
                    'net', 'TVPI', '1', 'held', 'MISSING_INPUT', '필수 입력 누락') RETURNING id INTO result;
        INSERT INTO kic.validation_input VALUES (result, obs, 'contributed', f1, 'Synthetic Fund', '2026-03-31', 'net');
        BEGIN
            INSERT INTO kic.observation_evidence VALUES (obs, f1, other_cell, 'UNIT');
            RAISE EXCEPTION '다른 판본의 근거를 허용함';
        EXCEPTION WHEN foreign_key_violation THEN NULL;
        END;
        BEGIN
            INSERT INTO kic.validation_input VALUES (result, obs, 'distributed', f1, 'Other Synthetic Fund', '2026-03-31', 'net');
            RAISE EXCEPTION '다른 펀드 범위의 검증 입력을 허용함';
        EXCEPTION WHEN foreign_key_violation THEN NULL;
        END;
        BEGIN
            INSERT INTO kic.validation_result(request_id, expected_as_of_date, file_id, fund_key, as_of_date,
                                              basis, rule_code, rule_version, outcome, reason_code, reason)
                VALUES (validation_request, '2026-03-31', f1, 'Synthetic Fund', '2026-03-31',
                        'net', 'TVPI', '1', 'held', 'MISSING_INPUT', '필수 입력 누락');
            RAISE EXCEPTION '같은 검증 요청 ID의 결과를 중복 저장함';
        EXCEPTION WHEN unique_violation THEN NULL;
        END;
    END IF;

    IF to_regclass('kic.report') IS NOT NULL THEN
        INSERT INTO kic.report(id, request_id, validation_file_id, validation_id, title, template_code)
            VALUES (report_key, report_request, f1, result, 'Synthetic', 'tvpi');
        INSERT INTO kic.report_version(id, report_id, version_no, status) VALUES (version_key, report_key, 1, 'waiting_review');
        INSERT INTO kic.report_input VALUES (version_key, f1);
        INSERT INTO kic.report_section VALUES (version_key, 'performance', 'Synthetic held result');
        INSERT INTO kic.section_reference(version_id, section_key, file_id, validation_result_id)
            VALUES (version_key, 'performance', f1, result);
        IF NOT EXISTS (
            SELECT 1 FROM kic.section_reference s
            JOIN kic.validation_input i ON i.result_id = s.validation_result_id
            JOIN kic.observation_evidence e ON e.observation_id = i.observation_id
            JOIN kic.source_block b ON b.id = e.evidence_id
            WHERE s.version_id = version_key AND i.role = 'contributed' AND b.id = cell AND b.file_id = f1
        ) THEN
            RAISE EXCEPTION '합성 보고서에서 원문 셀로 역추적 실패';
        END IF;
        BEGIN
            INSERT INTO kic.section_reference(version_id, section_key, file_id, evidence_id, validation_result_id, quoted_text)
                VALUES (version_key, 'performance', f1, cell, result, '$10.0');
            RAISE EXCEPTION '한 인용 행에 두 대상을 허용함';
        EXCEPTION WHEN check_violation THEN NULL;
        END;
        BEGIN
            UPDATE kic.report_version SET status = 'rejected', reviewed_by = 'synthetic-reviewer', reviewed_at = now()
                WHERE id = version_key AND status = 'waiting_review';
            RAISE EXCEPTION '반려 사유 누락을 허용함';
        EXCEPTION WHEN check_violation THEN NULL;
        END;
        UPDATE kic.report_version SET status = 'approved', reviewed_by = 'synthetic-reviewer', reviewed_at = now()
            WHERE id = version_key AND status = 'waiting_review';
        IF NOT FOUND THEN
            RAISE EXCEPTION '검토 대기 판본을 승인하지 못함';
        END IF;
        UPDATE kic.report_version SET status = 'rejected', review_note = 'Synthetic rejection'
            WHERE id = version_key AND status = 'waiting_review';
        IF FOUND THEN
            RAISE EXCEPTION '최종 판본을 다시 검토함';
        END IF;
    END IF;

    IF to_regclass('kic.search_chunk') IS NOT NULL THEN
        INSERT INTO kic.search_chunk(file_id, fund_key, search_text, index_config)
            VALUES (f1, 'Synthetic Fund', 'synthetic text', 'fixture') RETURNING id INTO chunk;
        INSERT INTO kic.chunk_evidence VALUES (f1, chunk, cell, 1);
        BEGIN
            INSERT INTO kic.chunk_evidence VALUES (f1, chunk, other_cell, 2);
            RAISE EXCEPTION '다른 판본의 검색 근거를 허용함';
        EXCEPTION WHEN foreign_key_violation THEN NULL;
        END;
    END IF;

    IF to_regclass('kic.correction_change') IS NOT NULL THEN
        INSERT INTO kic.correction_change(corrected_file_id, previous_file_id, change_kind, match_status, old_evidence_id, new_evidence_id)
            VALUES (f2, f1, 'modified', 'confirmed', cell, other_cell);
        BEGIN
            INSERT INTO kic.correction_change(corrected_file_id, previous_file_id, change_kind, match_status, new_evidence_id)
                VALUES (f2, f1, 'added', 'confirmed', cell);
            RAISE EXCEPTION '새 정정 근거로 이전 파일 셀을 허용함';
        EXCEPTION WHEN foreign_key_violation THEN NULL;
        END;
    END IF;
END;
$verify$;

SELECT count(*) AS verified_tables FROM pg_tables WHERE schemaname = 'kic';
ROLLBACK;
