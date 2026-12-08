CREATE TABLE IF NOT EXISTS guild_setting (
    guild_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (guild_id, key)
);

CREATE TABLE IF NOT EXISTS guild_prefix (
    guild_id INTEGER PRIMARY KEY,
    prefix TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_prefix (
    user_id INTEGER PRIMARY KEY,
    prefix TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS system_message (
    guild_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    channel_id INTEGER NOT NULL,
    template TEXT NOT NULL,
    delete_after INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, kind, channel_id)
);

CREATE TABLE IF NOT EXISTS autorole (
    guild_id INTEGER NOT NULL,
    role_id INTEGER NOT NULL,
    target TEXT NOT NULL,
    PRIMARY KEY (guild_id, role_id)
);

CREATE TABLE IF NOT EXISTS lastfm_config (
    user_id INTEGER PRIMARY KEY,
    username TEXT NOT NULL,
    indexed_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS lastfm_artist (
    user_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    artist TEXT NOT NULL,
    plays INTEGER NOT NULL,
    PRIMARY KEY (user_id, artist)
);

CREATE TABLE IF NOT EXISTS lastfm_album (
    user_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    artist TEXT NOT NULL,
    album TEXT NOT NULL,
    plays INTEGER NOT NULL,
    PRIMARY KEY (user_id, artist, album)
);

CREATE TABLE IF NOT EXISTS lastfm_track (
    user_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    artist TEXT NOT NULL,
    track TEXT NOT NULL,
    plays INTEGER NOT NULL,
    PRIMARY KEY (user_id, artist, track)
);

CREATE TABLE IF NOT EXISTS lastfm_crown (
    guild_id INTEGER NOT NULL,
    artist TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    claimed_at INTEGER NOT NULL,
    PRIMARY KEY (guild_id, artist)
);

CREATE TABLE IF NOT EXISTS mod_case (
    guild_id INTEGER NOT NULL,
    case_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    moderator_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT 'No reason provided',
    duration INTEGER,
    role_id INTEGER,
    active INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (guild_id, case_id)
);

CREATE INDEX IF NOT EXISTS mod_case_user ON mod_case (guild_id, user_id);
CREATE INDEX IF NOT EXISTS mod_case_moderator ON mod_case (guild_id, moderator_id);

CREATE TABLE IF NOT EXISTS mod_hardban (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    moderator_id INTEGER,
    reason TEXT NOT NULL DEFAULT 'No reason provided',
    created_at INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS mod_forcenick (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    nickname TEXT NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS mod_immune (
    guild_id INTEGER NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, entity_type, entity_id)
);

CREATE TABLE IF NOT EXISTS mod_saved_roles (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    role_ids TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
