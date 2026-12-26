CREATE TABLE invitations (
    org text NOT NULL,
    project text NOT NULL,
    email text NOT NULL,
    role text NOT NULL CHECK (role IN ('viewer','editor')),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (org,project,email),
    FOREIGN KEY (org,project) REFERENCES projects ON DELETE CASCADE
);

CREATE TABLE comments (
    org text NOT NULL,
    project text NOT NULL,
    id text NOT NULL,
    layout_id text NOT NULL,
    object_id text NOT NULL,
    body text NOT NULL,
    actor text NOT NULL REFERENCES people,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org,project,id),
    FOREIGN KEY (org,project,layout_id) REFERENCES layouts ON DELETE CASCADE
);

CREATE TABLE rate_limits (
    key text PRIMARY KEY,
    hits integer NOT NULL,
    until_at timestamptz NOT NULL
);

ALTER TABLE shares ADD COLUMN id text;
UPDATE shares SET id=replace(gen_random_uuid()::text,'-','');
ALTER TABLE shares ALTER COLUMN id SET NOT NULL;
ALTER TABLE shares ADD UNIQUE (id);
ALTER TABLE org_roles ADD COLUMN last_factor bigint;
CREATE INDEX shares_layout ON shares(org,project,layout_id);
CREATE INDEX private_expiry ON projects(expires_at) WHERE expires_at IS NOT NULL;
