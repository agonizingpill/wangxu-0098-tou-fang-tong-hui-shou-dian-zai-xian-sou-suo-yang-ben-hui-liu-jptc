CREATE TABLE drop_searches (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_at timestamptz NOT NULL,
    material text NOT NULL CHECK (material IN ('glass','paper','fabric','metal')),
    grid_x smallint NOT NULL CHECK (grid_x BETWEEN 0 AND 99),
    grid_y smallint NOT NULL CHECK (grid_y BETWEEN 0 AND 99),
    max_results smallint NOT NULL CHECK (max_results BETWEEN 1 AND 10),
    maximum_distance smallint NOT NULL CHECK (maximum_distance BETWEEN 1 AND 99),
    policy_id bigint NOT NULL REFERENCES serving_policies(id),
    route text NOT NULL CHECK (route IN ('primary','fallback')),
    route_reason text NOT NULL CHECK (route_reason IN ('cache_hit','cache_miss','policy_override','cache_failure')),
    requested_by bigint NOT NULL REFERENCES users(id),
    CHECK ((route='primary') = (route_reason IN ('cache_hit','cache_miss')))
);
CREATE INDEX drop_searches_event ON drop_searches(event_at);

CREATE TABLE drop_exposures (
    search_id bigint NOT NULL REFERENCES drop_searches(id),
    point_code text NOT NULL,
    revision_id bigint NOT NULL,
    rank smallint NOT NULL CHECK (rank BETWEEN 1 AND 10),
    distance smallint NOT NULL CHECK (distance >= 0),
    PRIMARY KEY (search_id,point_code),
    UNIQUE (search_id,rank),
    UNIQUE (search_id,point_code,revision_id),
    FOREIGN KEY (point_code,revision_id) REFERENCES drop_revisions(point_code,id)
);

CREATE TABLE drop_feedback (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    search_id bigint NOT NULL,
    point_code text NOT NULL,
    revision_id bigint NOT NULL,
    observed_at timestamptz NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('accepted','declined')),
    supersedes bigint UNIQUE,
    note text NOT NULL CHECK (char_length(note) BETWEEN 2 AND 160),
    actor_id bigint NOT NULL REFERENCES users(id),
    UNIQUE (search_id,point_code,id),
    FOREIGN KEY (search_id,point_code,revision_id) REFERENCES drop_exposures(search_id,point_code,revision_id),
    FOREIGN KEY (search_id,point_code,supersedes) REFERENCES drop_feedback(search_id,point_code,id)
);
CREATE UNIQUE INDEX drop_initial_feedback ON drop_feedback(search_id,point_code) WHERE supersedes IS NULL;
