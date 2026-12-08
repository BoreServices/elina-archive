CREATE TABLE IF NOT EXISTS economy (
    user_id INTEGER PRIMARY KEY,
    wallet INTEGER NOT NULL DEFAULT 0,
    bank INTEGER NOT NULL DEFAULT 0,
    gems INTEGER NOT NULL DEFAULT 0,
    bank_capacity INTEGER NOT NULL DEFAULT 10000,
    last_daily INTEGER,
    daily_streak INTEGER NOT NULL DEFAULT 0,
    last_interest INTEGER,
    win_streak INTEGER NOT NULL DEFAULT 0,
    daily_gambled INTEGER NOT NULL DEFAULT 0,
    daily_gambled_at INTEGER NOT NULL DEFAULT 0,
    started INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS economy_job (
    user_id INTEGER PRIMARY KEY,
    current_job TEXT,
    job_level INTEGER NOT NULL DEFAULT 1,
    job_experience INTEGER NOT NULL DEFAULT 0,
    last_work INTEGER
);

CREATE TABLE IF NOT EXISTS economy_ledger (
    transaction_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    type TEXT NOT NULL,
    amount INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS economy_ledger_user
    ON economy_ledger (user_id, created_at);

CREATE TABLE IF NOT EXISTS shop_items (
    item_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL,
    price INTEGER NOT NULL,
    effect_type TEXT,
    effect_value REAL NOT NULL DEFAULT 1,
    duration INTEGER
);

CREATE TABLE IF NOT EXISTS user_items (
    user_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1,
    expires_at INTEGER,
    PRIMARY KEY (user_id, item_id)
);

