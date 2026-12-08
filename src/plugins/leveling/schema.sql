CREATE TABLE IF NOT EXISTS level_member (
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    scope TEXT NOT NULL,
    level INTEGER NOT NULL DEFAULT 0,
    xp INTEGER NOT NULL DEFAULT 0,
    voice_time INTEGER NOT NULL DEFAULT 0,
    sessions INTEGER NOT NULL DEFAULT 0,
    last_xp_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, member_id, scope)
);

CREATE INDEX IF NOT EXISTS level_member_ranking
    ON level_member (guild_id, scope, level DESC, xp DESC);

CREATE TABLE IF NOT EXISTS level_role (
    guild_id INTEGER NOT NULL,
    scope TEXT NOT NULL,
    level INTEGER NOT NULL,
    role_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, scope, level)
);

CREATE TABLE IF NOT EXISTS level_ignore (
    guild_id INTEGER NOT NULL,
    scope TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, scope, entity_type, entity_id)
);
