CREATE TABLE sample_runs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL,
    label_cutoff timestamptz NOT NULL,
    created_by bigint NOT NULL REFERENCES users(id),
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','ready')),
    sample_count integer,
    CHECK (starts_at < ends_at AND ends_at <= label_cutoff),
    CHECK ((state='ready') = (sample_count IS NOT NULL)),
    CHECK (sample_count >= 0)
);

CREATE TABLE drop_samples (
    run_id bigint NOT NULL REFERENCES sample_runs(id),
    search_id bigint NOT NULL,
    point_code text NOT NULL,
    revision_id bigint NOT NULL,
    feedback_id bigint NOT NULL,
    feature_time timestamptz NOT NULL,
    label_time timestamptz NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('accepted','declined')),
    features jsonb NOT NULL,
    PRIMARY KEY (run_id,search_id,point_code),
    FOREIGN KEY (search_id,point_code,revision_id) REFERENCES drop_exposures(search_id,point_code,revision_id),
    FOREIGN KEY (search_id,point_code,feedback_id) REFERENCES drop_feedback(search_id,point_code,id),
    CHECK (feature_time <= label_time)
);
