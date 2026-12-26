ALTER TABLE annotation_reviews ADD COLUMN geometry jsonb;
ALTER TABLE org_roles DROP CONSTRAINT org_roles_role_check;
ALTER TABLE org_roles ADD CHECK (role IN ('admin','editor','sales','annotator'));
ALTER TABLE complexes ADD COLUMN source text NOT NULL DEFAULT 'synthetic';
ALTER TABLE complexes ADD COLUMN event_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE buildings ADD COLUMN source text NOT NULL DEFAULT 'synthetic';
ALTER TABLE buildings ADD COLUMN event_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE plan_heads ADD COLUMN source text NOT NULL DEFAULT 'synthetic';
ALTER TABLE plan_heads ADD COLUMN event_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE searches ADD COLUMN replacement_id text;
ALTER TABLE searches ADD FOREIGN KEY(org,project,replacement_id) REFERENCES searches DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE organizations ADD COLUMN channels jsonb NOT NULL DEFAULT '{}';

CREATE TABLE catalog_publications (
    org text NOT NULL REFERENCES organizations,
    revision text NOT NULL,
    type_id text NOT NULL,
    project text NOT NULL DEFAULT 'catalog' CHECK (project='catalog'),
    plan_id text NOT NULL,
    old_id text,
    source text NOT NULL,
    publish_allowed boolean NOT NULL,
    display_allowed boolean NOT NULL,
    actor text NOT NULL REFERENCES people,
    published_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org,revision),
    UNIQUE (org,plan_id),
    FOREIGN KEY (org,project,type_id,plan_id) REFERENCES plan_revisions(org,project,type_id,id)
);

CREATE TABLE catalog_batches (
    org text NOT NULL REFERENCES organizations,
    id text NOT NULL,
    actor text NOT NULL REFERENCES people,
    kind text NOT NULL CHECK (kind IN ('csv','zip','snapshot')),
    payload jsonb NOT NULL,
    preview jsonb NOT NULL,
    job text UNIQUE REFERENCES jobs,
    result jsonb,
    occurred_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org,id)
);

CREATE UNIQUE INDEX snapshot_at ON catalog_batches(org,(payload->>'source'),occurred_at) WHERE kind='snapshot';

CREATE TABLE catalog_issues (
    org text NOT NULL REFERENCES organizations,
    id text NOT NULL,
    batch text,
    row_no integer,
    detail text NOT NULL,
    assignee text NOT NULL REFERENCES people,
    opened_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    PRIMARY KEY (org,id),
    FOREIGN KEY (org,batch) REFERENCES catalog_batches(org,id)
);

CREATE TABLE catalog_drawings (
    org text NOT NULL,
    project text NOT NULL DEFAULT 'catalog' CHECK (project='catalog'),
    asset_id text NOT NULL,
    type_id text NOT NULL,
    batch text NOT NULL,
    PRIMARY KEY(org,asset_id),
    UNIQUE(org,batch,type_id),
    FOREIGN KEY (org,project,asset_id) REFERENCES assets,
    FOREIGN KEY (org,batch) REFERENCES catalog_batches
);

CREATE TABLE stock_events (
    org text NOT NULL REFERENCES organizations,
    source text NOT NULL,
    unit_id text NOT NULL,
    occurred_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL CHECK(version>0),
    payload jsonb NOT NULL,
    outcome text NOT NULL,
    PRIMARY KEY(org,source,unit_id,occurred_at)
);
CREATE INDEX recent_stock ON stock_events(org,source,received_at DESC);
CREATE INDEX inventory_by_source ON units(org,source,event_at);
