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

CREATE TABLE IF NOT EXISTS fun_counting (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL,
    current_count INTEGER NOT NULL DEFAULT 0,
    high_score INTEGER NOT NULL DEFAULT 0,
    safe_mode INTEGER NOT NULL DEFAULT 1,
    allow_fails INTEGER NOT NULL DEFAULT 0,
    last_user_id INTEGER,
    success_emoji TEXT NOT NULL DEFAULT '✅',
    fail_emoji TEXT NOT NULL DEFAULT '❌'
);

CREATE TABLE IF NOT EXISTS fun_shutup (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS fun_uwulock (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS fun_blunt (
    guild_id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    hits INTEGER NOT NULL DEFAULT 0,
    passes INTEGER NOT NULL DEFAULT 0,
    members TEXT NOT NULL DEFAULT ''
);
