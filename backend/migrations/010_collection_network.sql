CREATE TABLE drop_points (
    code text PRIMARY KEY CHECK (code ~ '^[A-Z][A-Z0-9-]{2,19}$'),
    name text NOT NULL UNIQUE,
    district text NOT NULL,
    grid_x smallint NOT NULL CHECK (grid_x BETWEEN 0 AND 99),
    grid_y smallint NOT NULL CHECK (grid_y BETWEEN 0 AND 99)
);

CREATE TABLE drop_revisions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    point_code text NOT NULL REFERENCES drop_points(code),
    effective_at timestamptz NOT NULL,
    materials text[] NOT NULL CHECK (
        materials <@ ARRAY['glass','paper','fabric','metal']::text[] AND cardinality(materials) >= 1
    ),
    opens smallint NOT NULL CHECK (opens BETWEEN 0 AND 1439),
    closes smallint NOT NULL CHECK (closes BETWEEN opens + 1 AND 1440),
    intake_score smallint NOT NULL CHECK (intake_score BETWEEN 0 AND 100),
    active boolean NOT NULL,
    published_by bigint REFERENCES users(id),
    published_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (point_code,effective_at),
    UNIQUE (point_code,id)
);

CREATE TABLE serving_policies (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    mode text NOT NULL CHECK (mode IN ('primary','fallback')),
    rationale text NOT NULL CHECK (char_length(rationale) >= 2),
    changed_by bigint REFERENCES users(id),
    changed_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE fallback_rules (
    material text NOT NULL CHECK (material IN ('glass','paper','fabric','metal')),
    position smallint NOT NULL CHECK (position BETWEEN 1 AND 10),
    point_code text NOT NULL REFERENCES drop_points(code),
    PRIMARY KEY (material,position),
    UNIQUE (material,point_code)
);
