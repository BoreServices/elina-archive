CREATE TABLE IF NOT EXISTS counter (
    guild_id INTEGER NOT NULL,
    module TEXT NOT NULL,
    role_id INTEGER NOT NULL DEFAULT 0,
    channel_id INTEGER NOT NULL,
    channel_type TEXT NOT NULL,
    template TEXT NOT NULL,
    created_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, module, role_id)
);

CREATE INDEX IF NOT EXISTS counter_channel ON counter (channel_id);
