CREATE TABLE organizations (
    id text PRIMARY KEY,
    name text NOT NULL,
    catalog_revision text NOT NULL,
    domains text[] NOT NULL DEFAULT '{}',
    theme jsonb NOT NULL DEFAULT '{}',
    tariff jsonb NOT NULL DEFAULT '{}',
    enabled boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE people (
    id text PRIMARY KEY,
    email text UNIQUE,
    verified_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((email IS NULL) = (verified_at IS NULL))
);

CREATE TABLE org_roles (
    org text NOT NULL REFERENCES organizations,
    actor text NOT NULL REFERENCES people,
    role text NOT NULL CHECK (role IN ('admin','editor','sales')),
    PRIMARY KEY (org,actor)
);

CREATE TABLE projects (
    org text NOT NULL REFERENCES organizations,
    id text NOT NULL,
    name text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('private','catalog')),
    owner_id text NOT NULL REFERENCES people,
    expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org,id),
    CHECK ((kind='catalog')=(id='catalog'))
);

CREATE TABLE project_access (
    org text NOT NULL,
    project text NOT NULL,
    actor text NOT NULL REFERENCES people,
    role text NOT NULL CHECK (role IN ('owner','editor','viewer')),
    PRIMARY KEY (org,project,actor),
    FOREIGN KEY (org,project) REFERENCES projects ON DELETE CASCADE
);

CREATE TABLE sessions (
    digest text PRIMARY KEY,
    org text NOT NULL REFERENCES organizations,
    actor text NOT NULL REFERENCES people,
    expires_at timestamptz NOT NULL,
    elevated_until timestamptz,
    widget_complex text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX sessions_expiry ON sessions(expires_at);

CREATE TABLE challenges (
    digest text PRIMARY KEY,
    org text NOT NULL REFERENCES organizations,
    actor text NOT NULL REFERENCES people,
    email text NOT NULL,
    expires_at timestamptz NOT NULL
);

CREATE TABLE audit (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    org text NOT NULL REFERENCES organizations,
    project text NOT NULL,
    actor text NOT NULL,
    action text NOT NULL,
    subject text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE assets (
    org text NOT NULL,
    project text NOT NULL,
    id text NOT NULL,
    mime text NOT NULL,
    bytes bigint NOT NULL CHECK (bytes > 0),
    sha256 text NOT NULL,
    pages jsonb NOT NULL,
    author text NOT NULL REFERENCES people,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org,project,id),
    FOREIGN KEY (org,project) REFERENCES projects ON DELETE CASCADE
);

CREATE TABLE plan_revisions (
    org text NOT NULL,
    project text NOT NULL,
    id text NOT NULL,
    type_id text NOT NULL,
    parent_id text,
    body jsonb NOT NULL,
    asset_id text,
    page integer CHECK (page >= 0),
    author text NOT NULL REFERENCES people,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    PRIMARY KEY (org,project,id),
    UNIQUE (org,project,type_id,id),
    FOREIGN KEY (org,project) REFERENCES projects ON DELETE CASCADE,
    FOREIGN KEY (org,project,type_id,parent_id) REFERENCES plan_revisions(org,project,type_id,id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (org,project,asset_id) REFERENCES assets DEFERRABLE INITIALLY DEFERRED,
    CHECK (body->>'id'=id AND body->>'typeId'=type_id),
    CHECK (published_at IS NULL OR (project='catalog' AND (body->>'checked')::boolean))
);

CREATE TABLE plan_heads (
    org text NOT NULL,
    project text NOT NULL,
    type_id text NOT NULL,
    current_id text NOT NULL,
    published_id text,
    PRIMARY KEY (org,project,type_id),
    FOREIGN KEY (org,project) REFERENCES projects ON DELETE CASCADE,
    FOREIGN KEY (org,project,type_id,current_id) REFERENCES plan_revisions(org,project,type_id,id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (org,project,type_id,published_id) REFERENCES plan_revisions(org,project,type_id,id) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE furniture (
    org text NOT NULL,
    project text NOT NULL,
    id text NOT NULL,
    parent_id text,
    body jsonb NOT NULL,
    author text NOT NULL REFERENCES people,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org,project,id),
    FOREIGN KEY (org,project) REFERENCES projects ON DELETE CASCADE,
    FOREIGN KEY (org,project,parent_id) REFERENCES furniture DEFERRABLE INITIALLY DEFERRED,
    CHECK (body->>'id'=id)
);

CREATE TABLE complexes (
    org text NOT NULL REFERENCES organizations,
    id text NOT NULL,
    name text NOT NULL,
    city text NOT NULL,
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (org,id)
);

CREATE TABLE buildings (
    org text NOT NULL,
    id text NOT NULL,
    complex_id text NOT NULL,
    name text NOT NULL,
    PRIMARY KEY (org,id),
    FOREIGN KEY (org,complex_id) REFERENCES complexes
);

CREATE TABLE units (
    org text NOT NULL,
    id text NOT NULL,
    project text NOT NULL DEFAULT 'catalog' CHECK (project='catalog'),
    building_id text NOT NULL,
    type_id text NOT NULL,
    rooms integer NOT NULL CHECK (rooms BETWEEN 0 AND 20),
    floor integer NOT NULL,
    price bigint NOT NULL CHECK (price > 0),
    source text NOT NULL,
    status text NOT NULL CHECK (status IN ('available','reserved','sold','missing')),
    event_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org,id),
    FOREIGN KEY (org,building_id) REFERENCES buildings,
    FOREIGN KEY (org,project,type_id) REFERENCES plan_heads
);

CREATE INDEX units_available ON units(org,type_id) WHERE status='available';

CREATE TABLE jobs (
    id text PRIMARY KEY,
    org text NOT NULL REFERENCES organizations,
    project text NOT NULL,
    actor text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('search','extract','export','crm','purge','import','resync','recheck')),
    payload jsonb NOT NULL,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','running','complete','failed','cancelled')),
    attempt integer NOT NULL DEFAULT 0,
    lease text,
    ready_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    error_code text,
    output jsonb,
    UNIQUE (org,project,id)
);

CREATE INDEX job_queue ON jobs(kind,ready_at,created_at) WHERE state IN ('pending','running');

CREATE TABLE searches (
    org text NOT NULL,
    project text NOT NULL,
    id text NOT NULL,
    actor text NOT NULL REFERENCES people,
    request_key text NOT NULL,
    query jsonb NOT NULL,
    total integer NOT NULL DEFAULT 0,
    first_verified timestamptz,
    PRIMARY KEY (org,project,id),
    UNIQUE (org,project,actor,request_key),
    FOREIGN KEY (org,project) REFERENCES projects ON DELETE CASCADE,
    FOREIGN KEY (org,project,id) REFERENCES jobs(org,project,id) ON DELETE CASCADE
);

CREATE TABLE layouts (
    org text NOT NULL,
    project text NOT NULL,
    id text NOT NULL,
    search_id text NOT NULL,
    plan_project text NOT NULL,
    plan_id text NOT NULL,
    furniture_id text NOT NULL,
    unit_ids text[] NOT NULL,
    body jsonb NOT NULL,
    versions jsonb NOT NULL,
    digest text NOT NULL,
    stale boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org,project,id),
    UNIQUE (org,project,search_id,plan_id),
    FOREIGN KEY (org,project,search_id) REFERENCES searches ON DELETE CASCADE,
    FOREIGN KEY (org,plan_project,plan_id) REFERENCES plan_revisions DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (org,project,furniture_id) REFERENCES furniture DEFERRABLE INITIALLY DEFERRED,
    CHECK (plan_project=project OR plan_project='catalog')
);

CREATE INDEX layout_cache ON layouts(org,project,digest) WHERE NOT stale;
CREATE INDEX layout_history ON layouts(org,plan_project,plan_id);

CREATE TABLE shares (
    digest text PRIMARY KEY,
    org text NOT NULL,
    project text NOT NULL,
    layout_id text NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    FOREIGN KEY (org,project,layout_id) REFERENCES layouts ON DELETE CASCADE
);

CREATE TABLE events (
    org text NOT NULL REFERENCES organizations,
    project text NOT NULL,
    id text NOT NULL,
    type text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    payload jsonb NOT NULL,
    occurred_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    delivered_at timestamptz,
    PRIMARY KEY (org,id)
);
