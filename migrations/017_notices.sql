ALTER TABLE leads ADD COLUMN updates boolean NOT NULL DEFAULT false;

CREATE TABLE visit_notices (
    org text NOT NULL,
    lead_id text NOT NULL,
    id text PRIMARY KEY,
    audience text NOT NULL CHECK (audience IN ('buyer','desk')),
    recipient text,
    stage text NOT NULL CHECK (stage IN ('requested','confirm_stock','confirmed','cancelled')),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','sending','sent','failed','skipped')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    ready_at timestamptz NOT NULL DEFAULT now(),
    lease text,
    changed_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (org,lead_id) REFERENCES leads(org,id) ON DELETE CASCADE,
    CHECK ((audience='desk')=(recipient IS NOT NULL)),
    CHECK ((state='sending')=(lease IS NOT NULL)),
    UNIQUE (org,lead_id,stage,audience)
);

CREATE INDEX visit_notices_ready ON visit_notices(ready_at,id) WHERE state IN ('pending','sending');

CREATE OR REPLACE VIEW handoff_activity WITH (security_barrier=true) AS
SELECT o.id AS org,
    (SELECT count(*) FROM jobs j WHERE j.org=o.id AND j.state='running' AND j.kind<>'purge') AS running,
    (SELECT count(*) FROM lead_events a JOIN events e ON (a.org,a.event_id)=(e.org,e.id)
        JOIN jobs j ON (j.org,j.id)=(a.org,a.job) WHERE a.org=o.id AND e.delivered_at IS NULL
        AND j.state<>'cancelled') +
    (SELECT count(*) FROM visit_notices n WHERE n.org=o.id AND n.state IN ('pending','sending')) AS deliveries,
    (SELECT count(*) FROM leads l WHERE l.org=o.id AND l.erased_at IS NULL
        AND l.stage IN ('requested','confirm_stock','confirmed')) AS meetings,
    (SELECT count(*) FROM orders r WHERE r.org=o.id AND r.status='pending') AS orders
FROM organizations o;
