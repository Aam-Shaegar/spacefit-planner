ALTER TABLE organizations ADD COLUMN experience jsonb NOT NULL DEFAULT '{}';
ALTER TABLE organizations ADD COLUMN settings_version bigint NOT NULL DEFAULT 0 CHECK (settings_version >= 0);
CREATE TABLE company_history (
    org text NOT NULL REFERENCES organizations,
    version bigint NOT NULL CHECK (version >= 0),
    profile jsonb NOT NULL,
    replaced_by text NOT NULL REFERENCES people,
    replaced_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org,version)
);
CREATE TABLE company_images (
    org text NOT NULL REFERENCES organizations,
    digest text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    png bytea NOT NULL CHECK (octet_length(png) BETWEEN 1 AND 300000),
    PRIMARY KEY (org,digest)
);
