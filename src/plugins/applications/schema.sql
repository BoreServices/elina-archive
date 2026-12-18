CREATE TABLE IF NOT EXISTS applications (
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    questions TEXT DEFAULT '[]',
    status INTEGER DEFAULT 1,
    roles TEXT DEFAULT '[]',
    channel_id INTEGER,
    PRIMARY KEY (guild_id, name)
);

CREATE TABLE IF NOT EXISTS application_responses (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    application_name TEXT NOT NULL,
    responses TEXT NOT NULL,
    upvotes INTEGER DEFAULT 0,
    downvotes INTEGER DEFAULT 0,
    status TEXT DEFAULT 'pending',
    reason TEXT,
    created_at INTEGER
);

CREATE TABLE IF NOT EXISTS application_votes (
    message_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    vote INTEGER,
    PRIMARY KEY (message_id, user_id)
);
