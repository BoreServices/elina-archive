CREATE TABLE IF NOT EXISTS ticket (
    guild_id INTEGER PRIMARY KEY,
    open_embed TEXT,
    category_id INTEGER,
    logs INTEGER,
    support_roles TEXT DEFAULT '[]',
    "limit" INTEGER DEFAULT 1,
    claiming INTEGER DEFAULT 0,
    claiming_private INTEGER DEFAULT 0,
    owner_role INTEGER,
    counter INTEGER DEFAULT 1,
    counter_status INTEGER DEFAULT 0,
    closed INTEGER,
    panel_channel_id INTEGER,
    panel_message_id INTEGER
);

CREATE TABLE IF NOT EXISTS ticket_topics (
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    description TEXT,
    emoji TEXT,
    embed TEXT,
    category_id INTEGER,
    support_roles TEXT DEFAULT '[]',
    channel_name TEXT,
    channel_topic TEXT,
    status INTEGER DEFAULT 1,
    weight INTEGER DEFAULT 0,
    PRIMARY KEY (guild_id, name)
);

CREATE TABLE IF NOT EXISTS ticket_modals (
    guild_id INTEGER NOT NULL,
    topic TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT,
    code TEXT,
    required INTEGER DEFAULT 1,
    style INTEGER DEFAULT 0,
    PRIMARY KEY (guild_id, topic, name)
);

CREATE TABLE IF NOT EXISTS ticket_opened (
    guild_id INTEGER NOT NULL,
    channel_id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    topic TEXT DEFAULT 'default',
    claimed_by INTEGER,
    closed INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ticket_claims (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id, channel_id)
);

CREATE TABLE IF NOT EXISTS ticket_blacklist (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    reason TEXT,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS ticket_statuses (
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    category_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, name)
);

CREATE TABLE IF NOT EXISTS ticket_transcripts (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    moderator_id INTEGER,
    id TEXT PRIMARY KEY,
    topic TEXT DEFAULT 'Support',
    "timestamp" INTEGER,
    content TEXT
);
