ALTER TABLE model_policy ADD COLUMN revision bigint NOT NULL DEFAULT 0;
ALTER TABLE model_policy ADD COLUMN run_id text;
ALTER TABLE model_policy ADD COLUMN sources text[] NOT NULL DEFAULT '{}';
ALTER TABLE model_policy ADD COLUMN artifact text;
ALTER TABLE recognitions ADD COLUMN run_id text;
CREATE INDEX trial_predictions ON recognitions(org,run_id,lane);
CREATE UNIQUE INDEX one_recheck ON recognitions(org,project,original_id) WHERE lane='recheck';

CREATE TABLE evaluations (
    org text NOT NULL REFERENCES organizations,
    digest text NOT NULL,
    version text NOT NULL,
    artifact text NOT NULL,
    protocol text NOT NULL,
    synthetic boolean NOT NULL,
    metrics jsonb NOT NULL,
    submitted_by text NOT NULL REFERENCES people,
    submitted_at timestamptz NOT NULL DEFAULT now(),
    reviewed_by text REFERENCES people,
    reviewed_at timestamptz,
    accepted boolean,
    PRIMARY KEY (org,digest),
    CHECK (reviewed_by IS NULL OR submitted_by<>reviewed_by),
    CHECK ((reviewed_by IS NULL)=(accepted IS NULL) AND (reviewed_at IS NULL)=(accepted IS NULL))
);

CREATE TABLE evaluation_groups (
    org text NOT NULL,
    digest text NOT NULL,
    version text NOT NULL,
    artifact text NOT NULL,
    synthetic boolean NOT NULL,
    instance text NOT NULL,
    drawing text NOT NULL,
    measurement text NOT NULL,
    PRIMARY KEY (org,version,artifact,synthetic,instance),
    UNIQUE (org,version,artifact,synthetic,drawing),
    UNIQUE (org,version,artifact,synthetic,measurement),
    FOREIGN KEY (org,digest) REFERENCES evaluations ON DELETE CASCADE
);

CREATE TABLE model_changes (
    org text NOT NULL REFERENCES organizations,
    revision bigint NOT NULL,
    run_id text NOT NULL,
    baseline text NOT NULL,
    candidate text NOT NULL,
    artifact text,
    phase text NOT NULL,
    sources text[] NOT NULL,
    actor text NOT NULL,
    reason text NOT NULL,
    effects jsonb NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org,revision)
);

CREATE TABLE plan_stops (
    org text NOT NULL,
    project text NOT NULL,
    plan_id text NOT NULL,
    reason text NOT NULL,
    actor text NOT NULL,
    stopped_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org,project,plan_id),
    FOREIGN KEY (org,project,plan_id) REFERENCES plan_revisions ON DELETE CASCADE
);

CREATE INDEX checked_layers ON plan_checks(org,project,recognition_id);
CREATE INDEX affected_layouts ON layouts(org,plan_project,plan_id) WHERE NOT stale;
CREATE INDEX observed_jobs ON jobs(org,created_at);
CREATE INDEX review_dates ON evaluations(org,version,reviewed_at DESC NULLS LAST);
