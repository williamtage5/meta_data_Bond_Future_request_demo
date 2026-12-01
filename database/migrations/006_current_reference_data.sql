-- Keep one current reference batch and expose a stable set of read views.
DROP VIEW IF EXISTS latest_reference_batch;
DROP VIEW IF EXISTS latest_future_contracts;
DROP VIEW IF EXISTS latest_deliverable_bonds;
DROP VIEW IF EXISTS latest_bond_static;
DROP VIEW IF EXISTS latest_bond_valuations;
DROP VIEW IF EXISTS latest_funding_rates;

DROP TABLE IF EXISTS published_deliverable_bonds;
DROP TABLE IF EXISTS published_bond_valuations;
DROP TABLE IF EXISTS published_bond_static;
DROP TABLE IF EXISTS published_future_contracts;
DROP TABLE IF EXISTS published_funding_rates;

DROP TABLE IF EXISTS deliverable_bond_versions;
DROP TABLE IF EXISTS future_contract_versions;
DROP TABLE IF EXISTS bond_static_versions;
DROP TABLE IF EXISTS bond_valuation_daily;
DROP TABLE IF EXISTS funding_rate_daily;
DROP TABLE IF EXISTS source_watermarks;
DROP TABLE IF EXISTS refresh_runs;

CREATE TABLE IF NOT EXISTS reference_batches (
    batch_id INTEGER PRIMARY KEY,
    business_date TEXT NOT NULL UNIQUE,
    query_as_of TEXT NOT NULL,
    published_at TEXT NOT NULL,
    contract_count INTEGER NOT NULL,
    deliverable_count INTEGER NOT NULL,
    bond_count INTEGER NOT NULL,
    valuation_count INTEGER NOT NULL,
    funding_count INTEGER NOT NULL,
    warnings TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_refresh_runs (
    id INTEGER PRIMARY KEY,
    business_date TEXT NOT NULL,
    query_as_of TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('published', 'published_with_fallback', 'failed')),
    batch_id INTEGER REFERENCES reference_batches(batch_id),
    error_summary TEXT
);

CREATE TABLE IF NOT EXISTS current_future_contracts (
    future_code TEXT PRIMARY KEY NOT NULL,
    list_date TEXT NOT NULL,
    first_delivery_date TEXT NOT NULL,
    last_delivery_date TEXT NOT NULL,
    last_trading_date TEXT,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    source_id INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS current_bond_static (
    bond_code TEXT PRIMARY KEY NOT NULL,
    par_value TEXT NOT NULL,
    coupon_rate TEXT NOT NULL,
    frequency INTEGER NOT NULL,
    carry_date TEXT NOT NULL,
    maturity_date TEXT NOT NULL,
    day_count TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT
);

CREATE TABLE IF NOT EXISTS current_deliverable_bonds (
    future_code TEXT NOT NULL REFERENCES current_future_contracts(future_code),
    bond_code TEXT NOT NULL REFERENCES current_bond_static(bond_code),
    exchange_conversion_factor TEXT NOT NULL,
    PRIMARY KEY (future_code, bond_code)
);

CREATE TABLE IF NOT EXISTS current_bond_valuations (
    bond_code TEXT PRIMARY KEY NOT NULL REFERENCES current_bond_static(bond_code),
    valuation_date TEXT NOT NULL,
    net_price TEXT,
    full_price TEXT,
    ytm TEXT,
    source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS current_funding_rates (
    source TEXT NOT NULL,
    tenor_days INTEGER NOT NULL,
    tenor_code TEXT NOT NULL,
    quote_date TEXT NOT NULL,
    rate TEXT NOT NULL,
    updated_at TEXT,
    PRIMARY KEY (source, tenor_days)
);

DELETE FROM daily_refresh_runs WHERE id <> (SELECT MAX(id) FROM daily_refresh_runs);
DELETE FROM daily_refresh_runs
    WHERE batch_id IS NOT NULL AND batch_id <> (SELECT MAX(batch_id) FROM reference_batches);
DELETE FROM reference_batches WHERE batch_id <> (SELECT MAX(batch_id) FROM reference_batches);
DROP INDEX IF EXISTS ix_reference_batches_published;
CREATE UNIQUE INDEX IF NOT EXISTS ix_one_reference_batch ON reference_batches ((1));
CREATE UNIQUE INDEX IF NOT EXISTS ix_one_daily_refresh_run ON daily_refresh_runs ((1));

CREATE VIEW latest_reference_batch AS SELECT * FROM reference_batches;
CREATE VIEW latest_future_contracts AS
    SELECT b.batch_id, c.* FROM current_future_contracts c CROSS JOIN latest_reference_batch b;
CREATE VIEW latest_deliverable_bonds AS
    SELECT b.batch_id, c.* FROM current_deliverable_bonds c CROSS JOIN latest_reference_batch b;
CREATE VIEW latest_bond_static AS
    SELECT b.batch_id, c.* FROM current_bond_static c CROSS JOIN latest_reference_batch b;
CREATE VIEW latest_bond_valuations AS
    SELECT b.batch_id, c.* FROM current_bond_valuations c CROSS JOIN latest_reference_batch b;
CREATE VIEW latest_funding_rates AS
    SELECT b.batch_id, c.* FROM current_funding_rates c CROSS JOIN latest_reference_batch b;
