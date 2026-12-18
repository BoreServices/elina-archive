CREATE TABLE IF NOT EXISTS responder (
    guild_id INTEGER NOT NULL,
    trigger TEXT NOT NULL,
    response TEXT NOT NULL,
    match_type TEXT NOT NULL DEFAULT 'exact',
    reply INTEGER NOT NULL DEFAULT 0,
    delete_trigger INTEGER NOT NULL DEFAULT 0,
    reactions TEXT NOT NULL DEFAULT '[]',
    created_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, trigger)
);

CREATE TABLE IF NOT EXISTS responder_scope (
    guild_id INTEGER NOT NULL,
    trigger TEXT NOT NULL,
    state TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, trigger, state, target_type, target_id)
);

CREATE TABLE IF NOT EXISTS autoreact (
    guild_id INTEGER NOT NULL,
    trigger TEXT NOT NULL,
    reactions TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (guild_id, trigger)
);

CREATE TABLE IF NOT EXISTS autoreact_channel (
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    reactions TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (guild_id, channel_id)
);
