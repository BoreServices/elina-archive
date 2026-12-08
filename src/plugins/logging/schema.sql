CREATE TABLE IF NOT EXISTS log_config (
    guild_id INTEGER NOT NULL,
    event TEXT NOT NULL,
    channel_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, event)
);
