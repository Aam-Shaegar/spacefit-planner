CREATE TABLE model_registry (
    org text NOT NULL REFERENCES organizations,
    version text NOT NULL,
    artifact text NOT NULL CHECK (artifact ~ '^[0-9a-f]{64}$'),
    checked_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org,version)
);
