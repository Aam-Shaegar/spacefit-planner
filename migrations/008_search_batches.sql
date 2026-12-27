ALTER TABLE searches ADD COLUMN workset jsonb;
ALTER TABLE searches ADD COLUMN slices integer NOT NULL DEFAULT 0 CHECK(slices>=0);
ALTER TABLE searches ADD COLUMN elapsed_ms bigint NOT NULL DEFAULT 0 CHECK(elapsed_ms>=0);
ALTER TABLE searches ADD COLUMN cache_hits integer NOT NULL DEFAULT 0 CHECK(cache_hits>=0);
ALTER TABLE searches ADD CONSTRAINT search_batch_length CHECK(workset IS NULL OR jsonb_array_length(workset)=total);
CREATE INDEX available_jobs ON jobs(ready_at,created_at) WHERE state IN ('pending','running');
