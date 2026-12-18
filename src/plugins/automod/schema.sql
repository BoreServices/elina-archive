CREATE TABLE IF NOT EXISTS automod_filter (
    guild_id INTEGER NOT NULL,
    filter TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    punishment TEXT NOT NULL DEFAULT 'delete',
    duration INTEGER NOT NULL DEFAULT 0,
    threshold INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (guild_id, filter)
);

CREATE TABLE IF NOT EXISTS automod_exempt (
    guild_id INTEGER NOT NULL,
    filter TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, filter, entity_type, entity_id)
);

CREATE TABLE IF NOT EXISTS automod_word (
    guild_id INTEGER NOT NULL,
    word TEXT NOT NULL,
    PRIMARY KEY (guild_id, word)
);
