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
