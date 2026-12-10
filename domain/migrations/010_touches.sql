CREATE TABLE slot_impressions (
    touch TEXT PRIMARY KEY,
    slot TEXT NOT NULL REFERENCES technician_slots(slot),
    region TEXT NOT NULL,
    skill TEXT NOT NULL,
    channel TEXT NOT NULL,
    user_key TEXT NOT NULL,
    occurred INTEGER NOT NULL,
    received INTEGER NOT NULL CHECK(received>=occurred)
);
CREATE TABLE touch_actions (
    event TEXT PRIMARY KEY,
    touch TEXT NOT NULL REFERENCES slot_impressions(touch),
    kind TEXT NOT NULL CHECK(kind IN ('click','booking','cancel')),
    booking_ref TEXT,
    occurred INTEGER NOT NULL,
    received INTEGER NOT NULL CHECK(received>=occurred),
    CHECK((kind='click' AND booking_ref IS NULL) OR (kind!='click' AND booking_ref IS NOT NULL))
);
CREATE INDEX touch_events_order ON touch_actions(touch,occurred,event);
CREATE INDEX exposures_cohort ON slot_impressions(region,skill,channel,occurred);
