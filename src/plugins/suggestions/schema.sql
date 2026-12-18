CREATE TABLE IF NOT EXISTS suggestion (
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER PRIMARY KEY,
    author_id INTEGER NOT NULL,
    content TEXT NOT NULL,
    upvotes TEXT NOT NULL DEFAULT '[]',
    downvotes TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending',
    moderator_id INTEGER,
    reason TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS suggestion_guild ON suggestion (guild_id);

CREATE TABLE IF NOT EXISTS suggestion_blacklist (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    reason TEXT,
    PRIMARY KEY (guild_id, user_id)
);
