CREATE TABLE IF NOT EXISTS social_reposter_disabled (
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    reposter TEXT NOT NULL,
    PRIMARY KEY (guild_id, channel_id, reposter)
);

CREATE TABLE IF NOT EXISTS social_feed (
    guild_id INTEGER NOT NULL,
    platform TEXT NOT NULL,
    username TEXT NOT NULL,
    channel_id INTEGER NOT NULL,
    template TEXT,
    role_id INTEGER,
    embeds INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (guild_id, platform, username)
);
