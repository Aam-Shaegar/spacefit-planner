CREATE TABLE handoffs (
    org text NOT NULL REFERENCES organizations,
    id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('export','suspend')),
    actor text NOT NULL REFERENCES people,
    revision text NOT NULL,
    recipient_digest text,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT now()+interval '15 minutes',
    completed_at timestamptz,
    revoked_at timestamptz,
    resumed_at timestamptz,
    archive_digest text,
    PRIMARY KEY(org,id),
    CHECK (recipient_digest IS NULL OR recipient_digest ~ '^[0-9a-f]{64}$'),
    CHECK (archive_digest IS NULL OR archive_digest ~ '^[0-9a-f]{64}$'),
    CHECK ((kind='export')=(recipient_digest IS NOT NULL)),
    CHECK ((kind='export' AND completed_at IS NOT NULL)=(archive_digest IS NOT NULL)),
    CHECK (completed_at IS NULL OR revoked_at IS NULL),
    CHECK (resumed_at IS NULL OR (kind='suspend' AND completed_at IS NOT NULL))
);
CREATE INDEX recent_handoffs ON handoffs(org,created_at DESC);
CREATE UNIQUE INDEX one_suspension ON handoffs(org) WHERE kind='suspend' AND completed_at IS NOT NULL AND resumed_at IS NULL;

CREATE VIEW handoff_records WITH (security_barrier=true) AS
SELECT org, 'complex' AS kind, id AS key, to_jsonb(c)-'org' AS body
FROM (SELECT org,id,name,city,active,source,event_at FROM complexes) c
UNION ALL
SELECT org, 'building', id, to_jsonb(b)-'org'
FROM (SELECT org,id,complex_id,name,source,event_at FROM buildings) b
UNION ALL
SELECT org, 'type', type_id, to_jsonb(h)-'org'
FROM (SELECT org,type_id,current_id,published_id,source,event_at FROM plan_heads WHERE project='catalog') h
UNION ALL
SELECT org, 'plan', id, to_jsonb(p)-'org'
FROM (SELECT org,id,type_id,parent_id,created_at,published_at,
    jsonb_build_object('id',body->'id','typeId',body->'typeId','title',body->'title',
    'rooms',body->'rooms','doors',body->'doors','windows',body->'windows','obstacles',body->'obstacles',
    'toleranceMm',body->'toleranceMm','checked',body->'checked','source',body->'source',
    'extractor',body->'extractor','calibration',body->'calibration') AS geometry
    FROM plan_revisions WHERE project='catalog') p
UNION ALL
SELECT org, 'unit', id, to_jsonb(u)-'org'
FROM (SELECT org,id,building_id,type_id,rooms,floor,price,source,status,event_at,received_at FROM units) u
UNION ALL
SELECT org, 'publication', revision, to_jsonb(r)-'org'
FROM (SELECT org,revision,type_id,plan_id,old_id,source,publish_allowed,display_allowed,published_at FROM catalog_publications) r
UNION ALL
SELECT org, 'statement', period::text, to_jsonb(s)-'org'
FROM (SELECT org,period,tariff,onboarding,complex_month,complexes,compute,storage,review,support,received,recorded_at FROM statements) s;

CREATE VIEW handoff_activity WITH (security_barrier=true) AS
SELECT o.id AS org,
    (SELECT count(*) FROM jobs j WHERE j.org=o.id AND j.state='running' AND j.kind<>'purge') AS running,
    (SELECT count(*) FROM lead_events a JOIN events e ON (a.org,a.event_id)=(e.org,e.id)
        JOIN jobs j ON (j.org,j.id)=(a.org,a.job) WHERE a.org=o.id AND e.delivered_at IS NULL
        AND j.state<>'cancelled') AS deliveries,
    (SELECT count(*) FROM leads l WHERE l.org=o.id AND l.erased_at IS NULL
        AND l.stage IN ('requested','confirm_stock','confirmed')) AS meetings,
    (SELECT count(*) FROM orders r WHERE r.org=o.id AND r.status='pending') AS orders
FROM organizations o;

CREATE VIEW handoff_admins WITH (security_barrier=true) AS
SELECT r.org,r.actor FROM org_roles r JOIN people p ON p.id=r.actor
WHERE r.role='admin' AND p.verified_at IS NOT NULL;
