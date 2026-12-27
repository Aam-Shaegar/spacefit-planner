ALTER TABLE shares ADD COLUMN unit_id text;
ALTER TABLE shares ADD FOREIGN KEY(org,unit_id) REFERENCES units;

CREATE TABLE email_codes (
    org text NOT NULL,
    project text NOT NULL,
    actor text NOT NULL REFERENCES people,
    id text NOT NULL,
    email text NOT NULL,
    digest text NOT NULL,
    expires_at timestamptz NOT NULL,
    attempts integer NOT NULL DEFAULT 0,
    verified_at timestamptz,
    PRIMARY KEY(org,project,actor,id),
    FOREIGN KEY(org,project) REFERENCES projects ON DELETE CASCADE
);

CREATE TABLE leads (
    org text NOT NULL,
    project text NOT NULL,
    actor text NOT NULL REFERENCES people,
    id text NOT NULL,
    request_key text NOT NULL,
    request_hash text NOT NULL,
    participant text,
    unit_id text NOT NULL,
    plan_id text NOT NULL,
    layout_id text,
    share_id text REFERENCES shares(id) ON DELETE SET NULL,
    channel text NOT NULL,
    email text,
    verified_at timestamptz,
    consent_version integer NOT NULL CHECK(consent_version=1),
    created_at timestamptz NOT NULL DEFAULT now(),
    appointment_at timestamptz NOT NULL,
    stage text NOT NULL CHECK(stage IN ('requested','confirm_stock','confirmed','visited','missed','cancelled')),
    revision integer NOT NULL DEFAULT 1,
    operator text REFERENCES people,
    minutes integer NOT NULL DEFAULT 0 CHECK(minutes>=0),
    complaint boolean NOT NULL DEFAULT false,
    stock_checked_at timestamptz,
    changed_at timestamptz NOT NULL DEFAULT now(),
    crm_id text,
    crm_visit_at timestamptz,
    erased_at timestamptz,
    PRIMARY KEY(org,id),
    UNIQUE(org,project,actor,request_key),
    FOREIGN KEY(org,participant) REFERENCES participants,
    FOREIGN KEY(org,unit_id) REFERENCES units
);

CREATE UNIQUE INDEX one_appointment ON leads(org,unit_id,appointment_at) WHERE stage IN ('requested','confirm_stock','confirmed');
CREATE INDEX lead_dashboard ON leads(org,changed_at DESC);
CREATE INDEX lead_cohort ON leads(org,participant);

CREATE TABLE lead_events (
    org text NOT NULL,
    lead_id text NOT NULL,
    event_id text NOT NULL,
    job text UNIQUE REFERENCES jobs,
    revision integer NOT NULL,
    external_id text,
    external_hash text,
    CHECK ((external_id IS NULL) = (external_hash IS NULL)),
    PRIMARY KEY(org,event_id),
    UNIQUE(org,lead_id,revision),
    UNIQUE(org,external_id),
    FOREIGN KEY(org,lead_id) REFERENCES leads,
    FOREIGN KEY(org,event_id) REFERENCES events
);
