ALTER TABLE org_roles ADD COLUMN factor_cipher bytea;

CREATE TABLE staff_invites (
    org text NOT NULL REFERENCES organizations,
    id text NOT NULL,
    email text NOT NULL,
    role text NOT NULL CHECK (role IN ('admin','sales','editor','annotator')),
    issuer text REFERENCES people,
    digest text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT now() + interval '24 hours',
    enrolling_session text,
    sealed bytea,
    setup_until timestamptz,
    PRIMARY KEY (org,id),
    UNIQUE (org,email),
    CHECK (issuer IS NOT NULL OR role='admin'),
    CHECK (num_nonnulls(enrolling_session,sealed,setup_until) IN (0,3))
);

CREATE UNIQUE INDEX only_first_admin ON staff_invites(org) WHERE issuer IS NULL;
CREATE INDEX staff_invites_expiry ON staff_invites(expires_at);
