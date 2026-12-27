ALTER TABLE challenges ADD COLUMN keep_draft boolean NOT NULL DEFAULT false;
CREATE INDEX project_actions ON audit(org,project,action);
CREATE INDEX private_owner ON projects(org,owner_id) WHERE kind='private';
