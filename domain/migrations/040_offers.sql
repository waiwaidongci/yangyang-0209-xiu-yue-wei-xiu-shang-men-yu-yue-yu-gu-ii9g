CREATE TABLE traffic_recommendations (
    ticket TEXT PRIMARY KEY,
    slot TEXT NOT NULL REFERENCES technician_slots(slot),
    model INTEGER NOT NULL REFERENCES repair_models(model),
    slot_revision INTEGER NOT NULL,
    views INTEGER NOT NULL CHECK(views>0),
    budget INTEGER NOT NULL CHECK(budget>0),
    prepared INTEGER NOT NULL,
    expires INTEGER NOT NULL CHECK(expires>prepared),
    outcome TEXT NOT NULL CHECK(outcome IN ('ready','acknowledged','expired')),
    noted INTEGER
);
CREATE INDEX planned_slot_traffic ON traffic_recommendations(slot,outcome,expires);
