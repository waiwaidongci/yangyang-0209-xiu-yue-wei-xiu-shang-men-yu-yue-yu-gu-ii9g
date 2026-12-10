-- SMS attribution sample sealing for on-site shift staffing.
CREATE TABLE staffing_seals (
    sample INTEGER PRIMARY KEY,
    district TEXT NOT NULL,
    batch TEXT,
    window INTEGER NOT NULL CHECK(window BETWEEN 1 AND 86400),
    sealed_at INTEGER NOT NULL,
    policy TEXT NOT NULL CHECK(policy IN ('schedule_first','receipt_first')),
    digest TEXT NOT NULL UNIQUE,
    shift_count INTEGER NOT NULL CHECK(shift_count>0),
    order_count INTEGER NOT NULL CHECK(order_count>=shift_count),
    staffing_total INTEGER NOT NULL CHECK(staffing_total>=0),
    divergent_count INTEGER NOT NULL CHECK(divergent_count>=0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE staffing_shift_results (
    sample INTEGER NOT NULL REFERENCES staffing_seals(sample),
    shift TEXT NOT NULL,
    seq INTEGER NOT NULL,
    window INTEGER NOT NULL,
    cohort INTEGER NOT NULL CHECK(cohort>0),
    raw_count INTEGER NOT NULL CHECK(raw_count>=0),
    cancelled INTEGER NOT NULL CHECK(cancelled>=0),
    receipted INTEGER NOT NULL CHECK(receipted>=0),
    confirmed INTEGER NOT NULL CHECK(confirmed>=0),
    cleared_positions INTEGER NOT NULL CHECK(cleared_positions>=0),
    divergent INTEGER NOT NULL CHECK(divergent>=0),
    schedule_occupied INTEGER NOT NULL CHECK(schedule_occupied>=0),
    receipt_staffing INTEGER NOT NULL CHECK(receipt_staffing>=0),
    staffing INTEGER NOT NULL CHECK(staffing>=0),
    decision TEXT NOT NULL CHECK(decision IN ('consistent','divergent_keep','divergent_release','unresolved')),
    unreceipted INTEGER NOT NULL DEFAULT 0 CHECK(unreceipted>=0),
    board_only INTEGER NOT NULL DEFAULT 0 CHECK(board_only>=0),
    PRIMARY KEY(sample,shift)
);
CREATE INDEX staffing_shift_sample ON staffing_shift_results(sample,seq);

CREATE TABLE staffing_order_findings (
    sample INTEGER NOT NULL REFERENCES staffing_seals(sample),
    shift TEXT NOT NULL,
    order_ref TEXT NOT NULL,
    seq INTEGER NOT NULL,
    cancel_offset INTEGER,
    in_window INTEGER NOT NULL CHECK(in_window IN (0,1)),
    has_receipt INTEGER NOT NULL CHECK(has_receipt IN (0,1)),
    schedule_cleared INTEGER NOT NULL CHECK(schedule_cleared IN (0,1)),
    state TEXT NOT NULL CHECK(state IN ('active','confirmed_cancel','divergent','schedule_void_only','cancel_unreceipted')),
    contributes INTEGER NOT NULL CHECK(contributes IN (0,1)),
    PRIMARY KEY(sample,shift,order_ref)
);
CREATE INDEX staffing_findings_divergent ON staffing_order_findings(sample,state);

-- Persistent intake registry for appointment facts, receipts and board corrections.
CREATE TABLE staffing_orders (
    district TEXT NOT NULL,
    shift TEXT NOT NULL,
    order_ref TEXT NOT NULL,
    cohort_start INTEGER,
    booked_at INTEGER,
    clicked_at INTEGER,
    cancelled_at INTEGER,
    cancel_offset INTEGER,
    has_receipt INTEGER NOT NULL DEFAULT 0 CHECK(has_receipt IN (0,1)),
    receipt_ref TEXT,
    receipt_at INTEGER,
    schedule_cleared INTEGER NOT NULL DEFAULT 0 CHECK(schedule_cleared IN (0,1)),
    schedule_voided_at INTEGER,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY(district,shift,order_ref)
);
CREATE INDEX staffing_orders_shift ON staffing_orders(district,shift);
