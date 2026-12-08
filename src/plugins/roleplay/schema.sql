CREATE TABLE IF NOT EXISTS roleplay (
    user_id INTEGER NOT NULL,
    target_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    amount INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, target_id, category)
);

CREATE INDEX IF NOT EXISTS roleplay_target
    ON roleplay (target_id, category);
