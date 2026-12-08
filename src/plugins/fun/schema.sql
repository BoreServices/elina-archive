CREATE TABLE IF NOT EXISTS fun_vape (
    user_id INTEGER PRIMARY KEY,
    flavor TEXT NOT NULL,
    hits INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fun_marriage (
    user_id INTEGER NOT NULL,
    partner_id INTEGER NOT NULL,
    marriage_date INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (user_id, partner_id)
);

CREATE TABLE IF NOT EXISTS fun_family (
    user_id INTEGER NOT NULL,
    related_id INTEGER NOT NULL,
    relationship TEXT NOT NULL,
    PRIMARY KEY (user_id, related_id)
);

CREATE TABLE IF NOT EXISTS fun_profile (
    user_id INTEGER PRIMARY KEY,
    bio TEXT NOT NULL
);
