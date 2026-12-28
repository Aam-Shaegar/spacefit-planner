ALTER TABLE organizations ADD COLUMN stock_version bigint NOT NULL DEFAULT 0 CHECK (stock_version>=0);

CREATE TABLE launch_reviews (
    org text PRIMARY KEY REFERENCES organizations,
    version bigint NOT NULL CHECK (version>0),
    environment text NOT NULL CHECK (environment IN ('development','staging','production')),
    settings_version bigint NOT NULL,
    catalog_revision text NOT NULL,
    stock_version bigint NOT NULL,
    operations text,
    support text,
    withdrawal text,
    stock boolean NOT NULL,
    visits boolean NOT NULL,
    recovery boolean NOT NULL,
    disputes boolean NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (org,operations) REFERENCES org_roles ON DELETE SET NULL (operations),
    FOREIGN KEY (org,support) REFERENCES org_roles ON DELETE SET NULL (support),
    FOREIGN KEY (org,withdrawal) REFERENCES org_roles ON DELETE SET NULL (withdrawal)
);
