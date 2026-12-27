ALTER TABLE leads ADD COLUMN assignee text REFERENCES people;
ALTER TABLE leads ADD COLUMN assignment integer NOT NULL DEFAULT 0 CHECK (assignment >= 0);
ALTER TABLE leads ADD CONSTRAINT assignment_internal CHECK (assignee IS NULL OR channel='@inbox');
CREATE UNIQUE INDEX one_guide_per_slot ON leads(org,assignee,appointment_at)
    WHERE assignee IS NOT NULL AND erased_at IS NULL AND stage IN ('requested','confirm_stock','confirmed');
CREATE INDEX office_calendar ON leads(org,appointment_at) INCLUDE(unit_id)
    WHERE erased_at IS NULL AND stage IN ('requested','confirm_stock','confirmed');
