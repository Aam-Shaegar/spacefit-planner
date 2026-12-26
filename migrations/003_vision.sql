CREATE TABLE model_policy (
    org text PRIMARY KEY REFERENCES organizations,
    phase text NOT NULL CHECK (phase IN ('primary','shadow','canary')),
    baseline text NOT NULL,
    candidate text,
    changed_at timestamptz NOT NULL DEFAULT now(),
    CHECK (phase='primary' OR (candidate IS NOT NULL AND candidate<>baseline))
);

CREATE TABLE recognitions (
    org text NOT NULL,
    project text NOT NULL,
    id text NOT NULL,
    asset_id text NOT NULL,
    operation text NOT NULL,
    request jsonb NOT NULL,
    version text NOT NULL,
    lane text NOT NULL CHECK (lane IN ('primary','shadow','canary','recheck')),
    original_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    layer_hash text,
    elapsed_ms integer CHECK (elapsed_ms >= 0),
    summary jsonb,
    withdrawn_at timestamptz,
    PRIMARY KEY (org,project,id),
    FOREIGN KEY (org,project,id) REFERENCES jobs(org,project,id) ON DELETE CASCADE,
    FOREIGN KEY (org,project,asset_id) REFERENCES assets ON DELETE CASCADE,
    FOREIGN KEY (org,project,original_id) REFERENCES recognitions ON DELETE CASCADE,
    CHECK ((summary IS NULL)=(layer_hash IS NULL)),
    CHECK ((original_id IS NULL)=(lane IN ('primary','canary')))
);

CREATE INDEX model_results ON recognitions(org,version,lane,created_at);
CREATE INDEX recognition_reuse ON recognitions(org,project,asset_id,operation);

CREATE TABLE plan_checks (
    org text NOT NULL,
    project text NOT NULL,
    plan_id text NOT NULL,
    recognition_id text NOT NULL,
    controls jsonb NOT NULL,
    actor text NOT NULL REFERENCES people,
    checked_at timestamptz NOT NULL DEFAULT now(),
    training_allowed boolean NOT NULL DEFAULT false,
    corrected boolean NOT NULL,
    rule_version text NOT NULL,
    PRIMARY KEY (org,project,plan_id),
    FOREIGN KEY (org,project,plan_id) REFERENCES plan_revisions ON DELETE CASCADE,
    FOREIGN KEY (org,project,recognition_id) REFERENCES recognitions ON DELETE CASCADE
);

CREATE TABLE annotation_reviews (
    org text NOT NULL,
    project text NOT NULL,
    plan_id text NOT NULL,
    state text NOT NULL CHECK (state IN ('pending','annotated','approved','rejected','withdrawn')),
    annotator text REFERENCES people,
    reviewer text REFERENCES people,
    created_at timestamptz NOT NULL DEFAULT now(),
    reviewed_at timestamptz,
    PRIMARY KEY (org,project,plan_id),
    FOREIGN KEY (org,project,plan_id) REFERENCES plan_checks ON DELETE CASCADE,
    CHECK (reviewer IS NULL OR reviewer<>annotator)
);
