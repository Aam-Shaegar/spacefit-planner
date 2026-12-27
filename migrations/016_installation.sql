CREATE TABLE spacefit_installation (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    org text NOT NULL,
    instance text NOT NULL,
    enrolled_at timestamptz NOT NULL DEFAULT now()
);
