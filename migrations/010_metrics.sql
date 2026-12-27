CREATE TABLE http_measurements (
    org text NOT NULL REFERENCES organizations,
    recorded_at timestamptz NOT NULL,
    batch text NOT NULL,
    operation text NOT NULL,
    category smallint NOT NULL CHECK(category BETWEEN 1 AND 5),
    upper_ms integer NOT NULL CHECK(upper_ms>0),
    samples integer NOT NULL CHECK(samples>0),
    PRIMARY KEY(org,batch,operation,category,upper_ms,recorded_at)
);
CREATE INDEX recent_http ON http_measurements(org,recorded_at);
CREATE INDEX prune_http ON http_measurements(recorded_at);
CREATE INDEX retry_incidents ON jobs(org,kind,finished_at) WHERE state='failed';
CREATE INDEX recent_model ON recognitions(org,created_at);
CREATE INDEX recent_reviews ON plan_checks(org,checked_at);

CREATE TABLE worker_heartbeat (
    process_id text PRIMARY KEY,
    kinds text[] NOT NULL,
    concurrency integer NOT NULL CHECK(concurrency>0),
    observed_at timestamptz NOT NULL DEFAULT now()
);
