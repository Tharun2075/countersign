-- Synthetic data, fictional, generated for a demo
-- Schema for the Countersign demo ledger.
-- Plain SQL: runs on PostgreSQL 15+ and YugabyteDB YSQL (no extensions) and on SQLite (offline mode).
-- Money is whole rupees (BIGINT). Dates are DATE (stored as ISO text on SQLite). Flags are 'Y'/'N' text.

DROP TABLE IF EXISTS employee_vendor_links;
DROP TABLE IF EXISTS purchase_request_lines;
DROP TABLE IF EXISTS purchase_requests;
DROP TABLE IF EXISTS purchase_orders;
DROP TABLE IF EXISTS vendor_events;
DROP TABLE IF EXISTS vendors;
DROP TABLE IF EXISTS employees;
DROP TABLE IF EXISTS cost_centres;

CREATE TABLE cost_centres (
    cost_centre_id   TEXT PRIMARY KEY,
    name             TEXT   NOT NULL,
    manager_id       TEXT   NOT NULL,
    opex_budget_inr  BIGINT NOT NULL CHECK (opex_budget_inr >= 0),
    opex_spent_inr   BIGINT NOT NULL CHECK (opex_spent_inr >= 0),
    capex_budget_inr BIGINT NOT NULL CHECK (capex_budget_inr >= 0),
    capex_spent_inr  BIGINT NOT NULL CHECK (capex_spent_inr >= 0)
);

CREATE TABLE employees (
    employee_id    TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    role           TEXT NOT NULL CHECK (role IN ('manager', 'requester')),
    cost_centre_id TEXT,
    manager_id     TEXT,
    email          TEXT NOT NULL
);

CREATE TABLE vendors (
    vendor_id        TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    gstin            TEXT NOT NULL,
    pan              TEXT NOT NULL,
    category         TEXT NOT NULL,
    address          TEXT NOT NULL,
    bank_ref         TEXT NOT NULL,
    phone            TEXT NOT NULL,
    director         TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('active', 'pending_onboarding', 'blacklisted')),
    onboarded_on     DATE,
    contract_ref     TEXT,
    contract_start   DATE,
    contract_expires DATE
);

CREATE TABLE vendor_events (
    event_id    TEXT PRIMARY KEY,
    vendor_id   TEXT NOT NULL REFERENCES vendors (vendor_id),
    event_date  DATE NOT NULL,
    event_type  TEXT NOT NULL,
    severity    TEXT NOT NULL,
    detail      TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    source_ref  TEXT
);

CREATE TABLE purchase_orders (
    po_id             TEXT PRIMARY KEY,
    vendor_id         TEXT NOT NULL REFERENCES vendors (vendor_id),
    cost_centre_id    TEXT NOT NULL REFERENCES cost_centres (cost_centre_id),
    requester_id      TEXT NOT NULL REFERENCES employees (employee_id),
    po_date           DATE NOT NULL,
    budget_line       TEXT NOT NULL CHECK (budget_line IN ('opex', 'capex')),
    amount_inr        BIGINT NOT NULL,
    outstanding_inr   BIGINT NOT NULL,
    status            TEXT NOT NULL CHECK (status IN ('open', 'partially_received')),
    expected_delivery DATE,
    invoice_ref       TEXT,
    description       TEXT
);

CREATE TABLE purchase_requests (
    pr_id               TEXT PRIMARY KEY,
    submitted_at        DATE NOT NULL,
    requester_id        TEXT NOT NULL REFERENCES employees (employee_id),
    cost_centre_id      TEXT NOT NULL REFERENCES cost_centres (cost_centre_id),
    vendor_id           TEXT NOT NULL REFERENCES vendors (vendor_id),
    budget_line         TEXT NOT NULL CHECK (budget_line IN ('opex', 'capex')),
    item_category       TEXT NOT NULL,
    asset_flag          TEXT NOT NULL CHECK (asset_flag IN ('Y', 'N')),
    amount_inr          BIGINT NOT NULL,
    item_summary        TEXT NOT NULL,
    justification       TEXT,
    quotes_attached     INTEGER NOT NULL,
    latest_quote_date   DATE,
    manager_approved_by TEXT,
    contract_ref        TEXT,
    emergency_flag      TEXT NOT NULL CHECK (emergency_flag IN ('Y', 'N')),
    invoice_ref         TEXT,
    decided_outcome     TEXT   -- written by the orchestrator: approve / reject / escalate (NULL = not yet decided)
);

CREATE TABLE purchase_request_lines (
    pr_id       TEXT    NOT NULL REFERENCES purchase_requests (pr_id),
    line_no     INTEGER NOT NULL,
    vendor_id   TEXT    NOT NULL REFERENCES vendors (vendor_id),
    description TEXT    NOT NULL,
    amount_inr  BIGINT  NOT NULL,
    PRIMARY KEY (pr_id, line_no)
);

CREATE TABLE employee_vendor_links (
    link_id     TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees (employee_id),
    vendor_id   TEXT NOT NULL REFERENCES vendors (vendor_id),
    status      TEXT NOT NULL CHECK (status IN ('declared_open', 'cleared')),
    declared_on DATE,
    note        TEXT
);

CREATE INDEX idx_events_vendor_date ON vendor_events (vendor_id, event_date);
CREATE INDEX idx_po_vendor ON purchase_orders (vendor_id);
CREATE INDEX idx_po_cc_line ON purchase_orders (cost_centre_id, budget_line);
CREATE INDEX idx_po_req_vendor ON purchase_orders (requester_id, vendor_id, po_date);
CREATE INDEX idx_po_invoice ON purchase_orders (invoice_ref);
CREATE INDEX idx_pr_req_vendor ON purchase_requests (requester_id, vendor_id, submitted_at);
CREATE INDEX idx_pr_cc_cat ON purchase_requests (cost_centre_id, item_category, submitted_at);
CREATE INDEX idx_vendor_address ON vendors (address);
CREATE INDEX idx_vendor_bank ON vendors (bank_ref);
