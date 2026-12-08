-- 回流总账：以现有样本窗口（sample_runs / drop_samples）为唯一入口，
-- 同一批曝光在总账中只占一个格位，格内按物料留存逐格明细。

-- 样本窗口提交的确定性批次键：相同窗口参数（含标签截点）视为同一批曝光，
-- 两班同时提交也只落一份。普通 /sample-runs 提交不带批次键（NULL 可重复）。
ALTER TABLE sample_runs ADD COLUMN IF NOT EXISTS batch_key text;
CREATE UNIQUE INDEX IF NOT EXISTS sample_runs_batch_key_uidx
    ON sample_runs(batch_key) WHERE batch_key IS NOT NULL;

-- drop_samples 的物料原本只在 features jsonb 中；固化为生成列并建索引，
-- 使 31 天 / 20 万条曝光的整批聚合走索引而不是逐条解析 jsonb。
ALTER TABLE drop_samples
    ADD COLUMN IF NOT EXISTS material text
    GENERATED ALWAYS AS (features ->> 'material') STORED;
CREATE INDEX IF NOT EXISTS drop_samples_run_material
    ON drop_samples(run_id, material);

-- 样本标签选取按 (search_id, point_code) 取截点前最新反馈，
-- 补充排序索引以支撑大批量窗口物化。
CREATE INDEX IF NOT EXISTS drop_feedback_window_label
    ON drop_feedback(search_id, point_code, observed_at DESC, id DESC);

-- 馆里规定的“月底补录更正归属口径”：
--   exposure_month   更正随曝光所在账期（补录更正算本月）
--   correction_month 更正按最新更正反馈的发生账期（跨月则算下月）
CREATE TABLE IF NOT EXISTS ledger_settings (
    id smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    correction_attribution text NOT NULL DEFAULT 'exposure_month'
        CHECK (correction_attribution IN ('exposure_month','correction_month')),
    updated_by bigint REFERENCES users(id),
    updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO ledger_settings(id) VALUES (1) ON CONFLICT (id) DO NOTHING;

-- 总账格位：一个样本窗口批次恰好对应一行（run_id 唯一）。
CREATE TABLE IF NOT EXISTS ledger_cells (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id bigint NOT NULL UNIQUE REFERENCES sample_runs(id),
    batch_key text,
    period text NOT NULL CHECK (period ~ '^\d{4}-(0[1-9]|1[0-2])$'),
    status text NOT NULL DEFAULT 'building'
        CHECK (status IN ('building','ready','no_judgeable')),
    total_count integer NOT NULL DEFAULT 0 CHECK (total_count >= 0),
    accepted_count integer NOT NULL DEFAULT 0 CHECK (accepted_count >= 0),
    declined_count integer NOT NULL DEFAULT 0 CHECK (declined_count >= 0),
    checkpoint_seq integer NOT NULL DEFAULT 0 CHECK (checkpoint_seq >= 0),
    source_sample_count integer,
    built_at timestamptz,
    created_by bigint REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (accepted_count + declined_count = total_count),
    CHECK ((status = 'building') = (built_at IS NULL)),
    CHECK (status <> 'building' OR total_count = 0)
);
CREATE INDEX IF NOT EXISTS ledger_cells_period ON ledger_cells(period);
CREATE INDEX IF NOT EXISTS ledger_cells_status ON ledger_cells(status);

-- 逐格明细：每个格位 × 物料一行，接收率与 drop_samples 同批聚合一致。
CREATE TABLE IF NOT EXISTS ledger_cell_materials (
    cell_id bigint NOT NULL REFERENCES ledger_cells(id) ON DELETE CASCADE,
    material text NOT NULL CHECK (material IN ('glass','paper','fabric','metal')),
    total_count integer NOT NULL CHECK (total_count >= 0),
    accepted_count integer NOT NULL CHECK (accepted_count >= 0),
    declined_count integer NOT NULL CHECK (declined_count >= 0),
    acceptance_rate double precision NOT NULL CHECK (acceptance_rate BETWEEN 0 AND 1),
    PRIMARY KEY (cell_id, material),
    CHECK (accepted_count + declined_count = total_count)
);
CREATE INDEX IF NOT EXISTS ledger_cell_materials_material
    ON ledger_cell_materials(material);

-- 已发布月报：发布时写入不可变快照，之后重算、改策略或补更正都不影响原报。
CREATE TABLE IF NOT EXISTS ledger_monthly_reports (
    period text PRIMARY KEY CHECK (period ~ '^\d{4}-(0[1-9]|1[0-2])$'),
    correction_attribution text NOT NULL
        CHECK (correction_attribution IN ('exposure_month','correction_month')),
    status text NOT NULL DEFAULT 'published' CHECK (status = 'published'),
    snapshot jsonb NOT NULL,
    cell_ids bigint[] NOT NULL DEFAULT '{}',
    published_by bigint REFERENCES users(id),
    published_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now()
);
