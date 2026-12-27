ALTER TABLE leads ADD COLUMN visit_zone text NOT NULL DEFAULT 'UTC';
ALTER TABLE leads ADD COLUMN company_version bigint NOT NULL DEFAULT 0 CHECK (company_version >= 0);
CREATE INDEX inbox_pending ON leads(org,stage,appointment_at) WHERE erased_at IS NULL;
