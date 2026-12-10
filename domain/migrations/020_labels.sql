CREATE TABLE attribution_cuts (
    sample INTEGER PRIMARY KEY,
    region TEXT NOT NULL,
    as_of INTEGER NOT NULL,
    lookback INTEGER NOT NULL,
    window INTEGER NOT NULL,
    mature INTEGER NOT NULL CHECK(mature>=0),
    immature INTEGER NOT NULL CHECK(immature>=0),
    digest TEXT NOT NULL,
    UNIQUE(region,as_of,lookback,window,digest)
);
CREATE TABLE cut_outcomes (
    sample INTEGER NOT NULL REFERENCES attribution_cuts(sample),
    touch TEXT NOT NULL REFERENCES slot_impressions(touch),
    skill TEXT NOT NULL,
    channel TEXT NOT NULL,
    clicked INTEGER NOT NULL CHECK(clicked IN (0,1)),
    booked INTEGER NOT NULL CHECK(booked IN (0,1) AND booked<=clicked),
    reason TEXT NOT NULL,
    PRIMARY KEY(sample,touch)
);
