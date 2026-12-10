CREATE TABLE repair_models (
    model INTEGER PRIMARY KEY,
    sample INTEGER NOT NULL REFERENCES attribution_cuts(sample),
    region TEXT NOT NULL,
    built INTEGER NOT NULL CHECK(built>=0),
    prior_ctr INTEGER NOT NULL CHECK(prior_ctr BETWEEN 1 AND 99),
    prior_cvr INTEGER NOT NULL CHECK(prior_cvr BETWEEN 1 AND 99),
    weight INTEGER NOT NULL CHECK(weight>0),
    minimum INTEGER NOT NULL CHECK(minimum>0),
    state TEXT NOT NULL CHECK(state IN ('draft','active','retired')),
    signed INTEGER
);
CREATE UNIQUE INDEX active_regional_model ON repair_models(region) WHERE state='active';
CREATE TABLE cohort_coefficients (
    model INTEGER NOT NULL REFERENCES repair_models(model),
    skill TEXT NOT NULL,
    channel TEXT NOT NULL,
    views INTEGER NOT NULL CHECK(views>0),
    clicks INTEGER NOT NULL CHECK(clicks BETWEEN 0 AND views),
    conversions INTEGER NOT NULL CHECK(conversions BETWEEN 0 AND clicks),
    PRIMARY KEY(model,skill,channel)
);
