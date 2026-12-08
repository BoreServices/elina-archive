CREATE TABLE IF NOT EXISTS utility_afk (
    user_id INTEGER PRIMARY KEY,
    status TEXT NOT NULL,
    left_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS utility_reminder (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    reminder TEXT NOT NULL,
    remind_at INTEGER NOT NULL,
    invoked_at INTEGER NOT NULL,
    message_url TEXT
);

CREATE INDEX IF NOT EXISTS utility_reminder_due ON utility_reminder (remind_at);
CREATE INDEX IF NOT EXISTS utility_reminder_user ON utility_reminder (user_id);

CREATE TABLE IF NOT EXISTS utility_highlight (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    word TEXT NOT NULL,
    PRIMARY KEY (guild_id, user_id, word)
);

CREATE INDEX IF NOT EXISTS utility_highlight_guild ON utility_highlight (guild_id);

CREATE TABLE IF NOT EXISTS utility_birthday (
    user_id INTEGER PRIMARY KEY,
    month INTEGER NOT NULL,
    day INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS utility_timezone (
    user_id INTEGER PRIMARY KEY,
    timezone TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS utility_avatar_history (
    user_id INTEGER NOT NULL,
    avatar_url TEXT NOT NULL,
    changed_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, avatar_url)
);

CREATE TABLE IF NOT EXISTS utility_avatar_setting (
    user_id INTEGER PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS utility_quote (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER,
    emoji TEXT,
    embeds INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS utility_notify (
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (kind, name, user_id)
);

CREATE TABLE IF NOT EXISTS utility_giveaway (
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    prize TEXT NOT NULL,
    emoji TEXT NOT NULL DEFAULT '🎉',
    winners INTEGER NOT NULL DEFAULT 1,
    required_role INTEGER,
    ends_at INTEGER NOT NULL,
    ended INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (guild_id, channel_id, message_id)
);

CREATE INDEX IF NOT EXISTS utility_giveaway_due ON utility_giveaway (ended, ends_at);
