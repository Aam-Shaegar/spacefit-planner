CREATE TABLE orders (
    org text NOT NULL REFERENCES organizations,
    id text NOT NULL,
    actor text NOT NULL REFERENCES people,
    channel text NOT NULL,
    sku text NOT NULL,
    amount bigint NOT NULL CHECK (amount>0),
    currency text NOT NULL CHECK (currency='RUB'),
    quantity integer NOT NULL CHECK (quantity>0),
    request_key text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','paid','cancelled','refunded')),
    provider_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org,id),
    UNIQUE (org,actor,request_key),
    UNIQUE (org,channel,provider_id)
);
CREATE INDEX order_history ON orders(org,actor,created_at DESC);

CREATE TABLE payment_receipts (
    org text NOT NULL,
    channel text NOT NULL,
    event_id text NOT NULL,
    order_id text NOT NULL,
    fingerprint text NOT NULL,
    status text NOT NULL CHECK (status IN ('paid','cancelled','refunded')),
    occurred_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org,channel,event_id),
    FOREIGN KEY(org,order_id) REFERENCES orders
);

CREATE TABLE meter_holds (
    org text NOT NULL,
    account text NOT NULL,
    kind text NOT NULL CHECK(kind IN ('comparison','plan')),
    operation text NOT NULL,
    period date NOT NULL DEFAULT date_trunc('month',now() AT TIME ZONE 'UTC')::date,
    job text NOT NULL UNIQUE REFERENCES jobs ON DELETE CASCADE,
    PRIMARY KEY(org,account,kind,operation)
);

CREATE TABLE ledger (
    org text NOT NULL REFERENCES organizations,
    account text NOT NULL,
    kind text NOT NULL CHECK(kind IN ('comparison','plan','purchase','refund')),
    operation text NOT NULL,
    units integer NOT NULL,
    period date NOT NULL DEFAULT date_trunc('month',now() AT TIME ZONE 'UTC')::date,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org,account,kind,operation),
    CHECK ((kind='comparison' AND units=-1) OR (kind='purchase' AND units>0)
        OR (kind='refund' AND units<0) OR (kind='plan' AND units=1))
);
CREATE INDEX metered_period ON ledger(org,period,kind);

CREATE TABLE statements (
    org text NOT NULL REFERENCES organizations,
    period date NOT NULL,
    actor text NOT NULL REFERENCES people,
    tariff text NOT NULL,
    onboarding bigint NOT NULL CHECK(onboarding>=0),
    complex_month bigint NOT NULL CHECK(complex_month>=0),
    complexes text[] NOT NULL,
    compute bigint NOT NULL CHECK(compute>=0),
    storage bigint NOT NULL CHECK(storage>=0),
    review bigint NOT NULL CHECK(review>=0),
    support bigint NOT NULL CHECK(support>=0),
    received bigint NOT NULL CHECK(received>=0),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org,period)
);
CREATE UNIQUE INDEX one_onboarding ON statements(org) WHERE onboarding>0;
