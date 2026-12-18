CREATE TABLE IF NOT EXISTS confess (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER,
    confession INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS confess_members (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    confession INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS confess_mute (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    confession INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id, confession)
);

CREATE TABLE IF NOT EXISTS confess_messages (
    message_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    confession INTEGER NOT NULL,
    root_confession INTEGER NOT NULL,
    thread_id INTEGER
);
