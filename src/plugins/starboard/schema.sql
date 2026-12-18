CREATE TABLE IF NOT EXISTS starboard_entry (
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    starboard_message_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, message_id)
);

CREATE INDEX IF NOT EXISTS starboard_entry_message
    ON starboard_entry (message_id);

CREATE INDEX IF NOT EXISTS starboard_entry_starboard_message
    ON starboard_entry (starboard_message_id);
