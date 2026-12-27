CREATE TABLE trials (
    org text NOT NULL,
    id text NOT NULL,
    complex_id text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    stopped_at timestamptz,
    actor text NOT NULL REFERENCES people,
    target_per_arm integer NOT NULL CHECK (target_per_arm>0),
    baseline numeric NOT NULL CHECK (baseline>0 AND baseline<1),
    uplift numeric NOT NULL CHECK (uplift>0 AND baseline+uplift<1),
    window_days integer NOT NULL CHECK (window_days>0),
    benchmark bigint CHECK(benchmark>=0),
    expense bigint CHECK(expense>=0),
    PRIMARY KEY(org,id),
    FOREIGN KEY(org,complex_id) REFERENCES complexes
);

CREATE UNIQUE INDEX one_trial ON trials(org,complex_id) WHERE stopped_at IS NULL;

CREATE TABLE participants (
    org text NOT NULL,
    trial text NOT NULL,
    id text NOT NULL,
    visitor_hash text NOT NULL,
    variant text NOT NULL CHECK (variant IN ('standard','widget')),
    assigned_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org,id),
    UNIQUE(org,trial,visitor_hash),
    FOREIGN KEY(org,trial) REFERENCES trials
);

CREATE INDEX trial_counts ON participants(org,trial,variant);
ALTER TABLE sessions ADD COLUMN widget_parent text;
ALTER TABLE sessions ADD COLUMN participant text;
ALTER TABLE sessions ADD FOREIGN KEY (org,participant) REFERENCES participants;
ALTER TABLE sessions ADD FOREIGN KEY (org,widget_complex) REFERENCES complexes;

CREATE TABLE selections (
    org text NOT NULL,
    project text NOT NULL,
    id text NOT NULL,
    participant text,
    unit_id text NOT NULL,
    layout_id text,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org,id),
    FOREIGN KEY (org,project) REFERENCES projects ON DELETE CASCADE,
    FOREIGN KEY (org,participant) REFERENCES participants,
    FOREIGN KEY (org,unit_id) REFERENCES units,
    FOREIGN KEY (org,project,layout_id) REFERENCES layouts ON DELETE CASCADE
);
