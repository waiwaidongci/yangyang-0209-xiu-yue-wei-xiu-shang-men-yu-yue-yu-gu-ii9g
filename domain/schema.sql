CREATE TABLE technician_slots (
    slot TEXT PRIMARY KEY,
    district TEXT NOT NULL,
    skill TEXT NOT NULL,
    contact_channel TEXT NOT NULL CHECK(contact_channel IN ('push','sms','web')),
    starts INTEGER NOT NULL,
    ends INTEGER NOT NULL CHECK(ends>starts),
    capacity INTEGER NOT NULL CHECK(capacity BETWEEN 1 AND 50),
    reserved INTEGER NOT NULL CHECK(reserved BETWEEN 0 AND capacity),
    state TEXT NOT NULL CHECK(state IN ('open','closed')),
    revision INTEGER NOT NULL CHECK(revision>0),
    edited INTEGER NOT NULL
);
CREATE TABLE slot_reservations (
    booking TEXT PRIMARY KEY,
    slot TEXT NOT NULL REFERENCES technician_slots(slot),
    booked INTEGER NOT NULL,
    stage TEXT NOT NULL CHECK(stage IN ('booked','void')),
    voided INTEGER
);
CREATE INDEX slots_by_district ON technician_slots(district,skill,starts);


CREATE TABLE slot_moves (
    movement INTEGER PRIMARY KEY,
    booking TEXT NOT NULL REFERENCES slot_reservations(booking),
    origin TEXT NOT NULL REFERENCES technician_slots(slot),
    destination TEXT NOT NULL REFERENCES technician_slots(slot),
    moved INTEGER NOT NULL,
    CHECK(origin<>destination)
);
