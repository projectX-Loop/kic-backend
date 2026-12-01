-- KIC 논리 ERD의 PostgreSQL 16 검토 초안. 기존 실행 스키마는 db/tvpi.sql이다.
-- 새 전용 DB에서 전체 검증 (DDL과 합성 검증 행까지 모두 롤백)
--   psql -X -v ON_ERROR_STOP=1 "$TEST_DATABASE_URL" -c BEGIN -c "SET LOCAL kic_draft.verify = on" -f docs/sql/kic_erd_draft.sql -c ROLLBACK
-- 적용할 때는 필요한 단계만 순서대로 한 트랜잭션에서 실행한다. 단계 4와 5는 서로 독립이다.
-- 단계별 누적 검증 예시 (n=1..5, '단계' 다음 숫자를 기준으로 자른다)
--   awk -v n=3 '/^-- 단계 [0-9]/ && $3+0>n {exit} {print}' docs/sql/kic_erd_draft.sql | psql -X -1 -v ON_ERROR_STOP=1 "$TEST_DATABASE_URL"
-- 위 누적 적용 예시는 빈 검토 DB용이다. 재실행 검증은 전체 롤백 명령을 사용한다.
--
-- 1번 작업과 일치하는 계약: 원문 셀·열·단위 → 관측값 → 역할별 검증 입력 → 인용한 절.
-- 원문 raw_value, 배율 적용 후 value, currency, scale을 분리한다. 금액/배수는 NUMERIC이다.
-- 제안한 변경: 현재 구현은 PDF 해시를 PK로 쓰고 bytea에 보관한다. ERD의 계열별 중복 방지와
-- 파일 키를 지원하기 위해 여기서는 별도 file_id와 UNIQUE(series_key, sha256)를 사용한다.
-- 현재 보고서 UUID/재시도 키는 분리해 논리 보고서, 검토 판본, 실행 시도로 표현한다.
-- 이 두 변경을 실제 도입할 때는 기존 ID 대응표와 원본 해시 대조가 필요하다.
-- 첫 규칙 범위는 단일 판본 TVPI다. 분기 간 증감, FX, OCR 좌표, 검색 엔진·임베딩 차원은 후속 결정이다.

-- 단계 1 | PDF 접수와 원문 위치 | 선행 없음
CREATE SCHEMA kic_draft;

CREATE TABLE kic_draft.input_file (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    series_key text NOT NULL,
    as_of_date date,                         -- 규정 문서는 재무 기준일이 없을 수 있다
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    file_ref text NOT NULL,                  -- 해시로 검증 가능한 불변 원본 키
    supersedes_file_id bigint,
    UNIQUE (series_key, sha256),
    UNIQUE (series_key, id),
    UNIQUE (id, supersedes_file_id),
    FOREIGN KEY (series_key, supersedes_file_id) REFERENCES kic_draft.input_file (series_key, id),
    CHECK (supersedes_file_id IS NULL OR supersedes_file_id <> id)
);

CREATE TABLE kic_draft.source_block (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_id bigint NOT NULL REFERENCES kic_draft.input_file,
    page integer NOT NULL CHECK (page >= 1),
    locator text NOT NULL,                   -- 예: 행 이름 / Total Capital Contributed
    kind text NOT NULL,
    raw_text text NOT NULL,
    UNIQUE (file_id, page, locator),
    UNIQUE (file_id, id)
);

-- 단계 2 | 수치 추출과 TVPI 검증 | 단계 1 필요
CREATE TABLE kic_draft.observation (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_id bigint NOT NULL REFERENCES kic_draft.input_file,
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

CREATE TABLE kic_draft.observation_evidence (
    observation_id bigint NOT NULL,
    file_id bigint NOT NULL,
    evidence_id bigint NOT NULL,
    role text NOT NULL,                      -- VALUE, COLUMN, UNIT, DEFINITION
    PRIMARY KEY (observation_id, role, evidence_id),
    FOREIGN KEY (file_id, observation_id) REFERENCES kic_draft.observation (file_id, id),
    FOREIGN KEY (file_id, evidence_id) REFERENCES kic_draft.source_block (file_id, id)
);

CREATE TABLE kic_draft.validation_result (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_id bigint NOT NULL REFERENCES kic_draft.input_file,
    fund_key text NOT NULL,
    as_of_date date NOT NULL,
    basis text NOT NULL,
    rule_code text NOT NULL,
    rule_version text NOT NULL,
    computed_value numeric,                  -- 계산 보류 시 NULL
    difference numeric,                      -- 공시값과 비교할 수 있을 때만 기록
    outcome text NOT NULL CHECK (outcome IN ('held', 'match', 'mismatch')),
    reason text,
    CHECK (computed_value IS NOT NULL OR difference IS NULL),
    CHECK (outcome = 'held' OR difference IS NOT NULL),
    CHECK (outcome <> 'held' OR NULLIF(btrim(reason), '') IS NOT NULL),
    UNIQUE (file_id, id),
    UNIQUE (file_id, fund_key, as_of_date, basis, id)
);

CREATE TABLE kic_draft.validation_input (
    result_id bigint NOT NULL,
    observation_id bigint NOT NULL,
    role text NOT NULL,                      -- contributed, distributed, residual, disclosed
    file_id bigint NOT NULL,
    fund_key text NOT NULL,
    as_of_date date NOT NULL,
    basis text NOT NULL,
    PRIMARY KEY (result_id, role),
    FOREIGN KEY (file_id, fund_key, as_of_date, basis, result_id)
        REFERENCES kic_draft.validation_result (file_id, fund_key, as_of_date, basis, id),
    FOREIGN KEY (file_id, fund_key, as_of_date, basis, observation_id)
        REFERENCES kic_draft.observation (file_id, fund_key, as_of_date, basis, id)
);
-- 수치 정렬·역할 선택·허용오차 정책은 검증 코드가 책임진다. 입력 0개인 보류 결과도 저장한다.

-- 단계 3 | 보고서 판본·입력 고정·절 인용 | 단계 1~2 필요, 검색 엔진 없이 도입 가능
CREATE TABLE kic_draft.report (
    id uuid PRIMARY KEY,
    title text NOT NULL,
    template_code text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE kic_draft.report_version (
    id uuid PRIMARY KEY,
    report_id uuid NOT NULL REFERENCES kic_draft.report,
    version_no integer NOT NULL CHECK (version_no > 0),
    base_version_id uuid,
    status text NOT NULL CHECK (status IN ('draft', 'waiting_review', 'approved', 'rejected')),
    reviewed_by text,
    reviewed_at timestamptz,
    review_note text,
    UNIQUE (report_id, version_no),
    UNIQUE (report_id, id),
    FOREIGN KEY (report_id, base_version_id) REFERENCES kic_draft.report_version (report_id, id),
    CHECK (base_version_id IS DISTINCT FROM id),
    CHECK ((status IN ('approved','rejected')) = (reviewed_at IS NOT NULL)),
    CHECK ((reviewed_at IS NULL) = (reviewed_by IS NULL)),
    CHECK (status <> 'rejected' OR NULLIF(btrim(review_note), '') IS NOT NULL)
);

CREATE TABLE kic_draft.report_input (
    version_id uuid REFERENCES kic_draft.report_version,
    file_id bigint REFERENCES kic_draft.input_file,
    PRIMARY KEY (version_id, file_id)
);

CREATE TABLE kic_draft.report_section (
    version_id uuid REFERENCES kic_draft.report_version,
    section_key text NOT NULL,
    body text NOT NULL,
    PRIMARY KEY (version_id, section_key)
);

CREATE TABLE kic_draft.section_reference (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    version_id uuid NOT NULL,
    section_key text NOT NULL,
    file_id bigint NOT NULL,
    evidence_id bigint,
    validation_result_id bigint,
    quoted_text text,
    CHECK (num_nonnulls(evidence_id, validation_result_id) = 1),
    CHECK ((evidence_id IS NULL) = (quoted_text IS NULL)),
    FOREIGN KEY (version_id, section_key) REFERENCES kic_draft.report_section,
    FOREIGN KEY (version_id, file_id) REFERENCES kic_draft.report_input,
    FOREIGN KEY (file_id, evidence_id) REFERENCES kic_draft.source_block (file_id, id),
    FOREIGN KEY (file_id, validation_result_id) REFERENCES kic_draft.validation_result (file_id, id)
);
-- 제출 트랜잭션에서 입력 1개 이상·필수 절·직접 인용 원문 일치를 검사하고 본문과 인용을 고정한다.

-- 단계 4 | 읽기 전용 검색 툴의 청크·근거 | 단계 1 필요
CREATE TABLE kic_draft.search_chunk (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_id bigint NOT NULL REFERENCES kic_draft.input_file,
    fund_key text,                           -- 규정 문서처럼 펀드 범위가 없으면 NULL
    search_text text NOT NULL,
    index_config text NOT NULL,
    UNIQUE (file_id, id)
);

CREATE TABLE kic_draft.chunk_evidence (
    file_id bigint NOT NULL,
    chunk_id bigint NOT NULL,
    evidence_id bigint NOT NULL,
    position integer NOT NULL CHECK (position >= 1),
    PRIMARY KEY (chunk_id, position),
    FOREIGN KEY (file_id, chunk_id) REFERENCES kic_draft.search_chunk (file_id, id),
    FOREIGN KEY (file_id, evidence_id) REFERENCES kic_draft.source_block (file_id, id)
);
-- 재청킹하면 이 단계의 레코드만 교체한다. 보고서 인용은 source_block을 가리킨다.

-- 단계 5 | 정정 영향과 실행 이력 | 단계 1~3 필요
CREATE TABLE kic_draft.correction_change (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    corrected_file_id bigint NOT NULL,
    previous_file_id bigint NOT NULL,
    change_kind text NOT NULL CHECK (change_kind IN ('added','modified','deleted')),
    match_status text NOT NULL CHECK (match_status IN ('confirmed','needs_review')),
    old_evidence_id bigint,
    new_evidence_id bigint,
    old_observation_id bigint,
    new_observation_id bigint,
    FOREIGN KEY (corrected_file_id, previous_file_id) REFERENCES kic_draft.input_file (id, supersedes_file_id),
    FOREIGN KEY (previous_file_id, old_evidence_id) REFERENCES kic_draft.source_block (file_id, id),
    FOREIGN KEY (corrected_file_id, new_evidence_id) REFERENCES kic_draft.source_block (file_id, id),
    FOREIGN KEY (previous_file_id, old_observation_id) REFERENCES kic_draft.observation (file_id, id),
    FOREIGN KEY (corrected_file_id, new_observation_id) REFERENCES kic_draft.observation (file_id, id),
    CHECK ((num_nonnulls(old_evidence_id, new_evidence_id) > 0) <>
           (num_nonnulls(old_observation_id, new_observation_id) > 0)),
    CHECK ((change_kind <> 'added') = (num_nonnulls(old_evidence_id, old_observation_id) = 1)),
    CHECK ((change_kind <> 'deleted') = (num_nonnulls(new_evidence_id, new_observation_id) = 1))
);

CREATE TABLE kic_draft.graph_run (
    id uuid PRIMARY KEY,                     -- 실행 시도마다 새 ID
    request_id uuid NOT NULL,                -- 같은 작성 요청을 재시도할 때 유지
    thread_id text NOT NULL,
    workflow text NOT NULL CHECK (workflow IN ('report','correction')),
    base_report_version_id uuid REFERENCES kic_draft.report_version,
    corrected_file_id bigint REFERENCES kic_draft.input_file,
    report_version_id uuid REFERENCES kic_draft.report_version,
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

-- 선택 검증 | kic_draft.verify=on인 검토 세션에서만 합성 행으로 제약을 확인한다.
DO $verify$
DECLARE
    f1 bigint;
    f2 bigint;
    cell bigint;
    obs bigint;
    result bigint;
    report_key uuid := gen_random_uuid();
    version_key uuid := gen_random_uuid();
BEGIN
    IF current_setting('kic_draft.verify', true) IS DISTINCT FROM 'on' THEN
        RETURN;
    END IF;
    BEGIN
        INSERT INTO kic_draft.input_file(series_key, sha256, file_ref)
            VALUES ('synthetic', repeat('a',64), 'synthetic/F1') RETURNING id INTO f1;
        INSERT INTO kic_draft.input_file(series_key, sha256, file_ref, supersedes_file_id)
            VALUES ('synthetic', repeat('b',64), 'synthetic/F2', f1) RETURNING id INTO f2;
        INSERT INTO kic_draft.source_block(file_id,page,locator,kind,raw_text)
            VALUES (f1,1,'Synthetic Fund / Contributed','cell','$10.0') RETURNING id INTO cell;
        INSERT INTO kic_draft.observation(file_id,fund_key,as_of_date,basis,metric_code,raw_value,value,unit,currency,scale)
            VALUES (f1,'Synthetic Fund','2026-03-31','net','contributed','$10.0',10000000,'money','USD',1000000)
            RETURNING id INTO obs;
        INSERT INTO kic_draft.observation_evidence VALUES (obs,f1,cell,'VALUE');
        INSERT INTO kic_draft.validation_result(file_id,fund_key,as_of_date,basis,rule_code,rule_version,outcome,reason)
            VALUES (f1,'Synthetic Fund','2026-03-31','net','TVPI','1','held','필수 입력 누락') RETURNING id INTO result;
        INSERT INTO kic_draft.validation_input VALUES (result,obs,'contributed',f1,'Synthetic Fund','2026-03-31','net');
        INSERT INTO kic_draft.report(id,title,template_code) VALUES (report_key,'Synthetic','TVPI');
        INSERT INTO kic_draft.report_version(id,report_id,version_no,status) VALUES (version_key,report_key,1,'draft');
        INSERT INTO kic_draft.report_input VALUES (version_key,f1);
        INSERT INTO kic_draft.report_section VALUES (version_key,'performance','Synthetic held result');
        INSERT INTO kic_draft.section_reference(version_id,section_key,file_id,validation_result_id)
            VALUES (version_key,'performance',f1,result);
        IF NOT EXISTS (
            SELECT 1 FROM kic_draft.section_reference s
            JOIN kic_draft.validation_input i ON i.result_id=s.validation_result_id
            JOIN kic_draft.observation_evidence e ON e.observation_id=i.observation_id
            JOIN kic_draft.source_block b ON b.id=e.evidence_id
            WHERE s.version_id=version_key AND i.role='contributed' AND b.id=cell AND b.file_id=f1
        ) THEN RAISE EXCEPTION '합성 보고서에서 원문 셀로 역추적 실패'; END IF;
        BEGIN
            INSERT INTO kic_draft.observation_evidence VALUES (obs,f2,cell,'UNIT');
            RAISE EXCEPTION '다른 판본의 근거를 허용함';
        EXCEPTION WHEN foreign_key_violation THEN NULL;
        END;
        BEGIN
            INSERT INTO kic_draft.section_reference(version_id,section_key,file_id,evidence_id,validation_result_id,quoted_text)
                VALUES (version_key,'performance',f1,cell,result,'$10.0');
            RAISE EXCEPTION '한 인용 행에 두 대상을 허용함';
        EXCEPTION WHEN check_violation THEN NULL;
        END;
        BEGIN
            INSERT INTO kic_draft.correction_change(corrected_file_id,previous_file_id,change_kind,match_status,new_evidence_id)
                VALUES (f2,f1,'added','confirmed',cell);
            RAISE EXCEPTION '새 정정 근거로 이전 파일 셀을 허용함';
        EXCEPTION WHEN foreign_key_violation THEN NULL;
        END;
        RAISE EXCEPTION USING ERRCODE = 'Z0001', MESSAGE = '합성 행 정리';
    EXCEPTION WHEN SQLSTATE 'Z0001' THEN NULL;
    END;
    RAISE NOTICE '합성 TVPI 계보, 판본 격리, 인용 대상, 정정 근거 검증 통과';
END;
$verify$;
