from typing import Any

from src.core.database import Database


class Settings:
    def __init__(self, database: Database) -> None:
        self.database = database
        self._values: dict[tuple[int, str], str] = {}
        self._guild_prefixes: dict[int, str] = {}
        self._user_prefixes: dict[int, str] = {}

    async def get(
        self, guild_id: int | None, key: str, default: str | None = None
    ) -> str | None:
        if guild_id is None:
            return default
        if (guild_id, key) in self._values:
            return self._values[(guild_id, key)]

        record = await self.database.fetchone(
            "SELECT value FROM guild_setting WHERE guild_id = ? AND key = ?",
            (guild_id, key),
        )
        if record is None:
            return default

        self._values[(guild_id, key)] = record["value"]
        return record["value"]

    async def get_int(
        self, guild_id: int | None, key: str, default: int = 0
    ) -> int:
        value = await self.get(guild_id, key)
        return int(value) if value is not None else default

    async def set(self, guild_id: int, key: str, value: Any) -> None:
        stored = str(value)
        await self.database.execute(
            """
            INSERT INTO guild_setting (guild_id, key, value) VALUES (?, ?, ?)
            ON CONFLICT (guild_id, key) DO UPDATE SET value = excluded.value
            """,
            (guild_id, key, stored),
        )
        self._values[(guild_id, key)] = stored

    async def remove(self, guild_id: int, key: str) -> None:
        await self.database.execute(
            "DELETE FROM guild_setting WHERE guild_id = ? AND key = ?",
            (guild_id, key),
        )
        self._values.pop((guild_id, key), None)

    async def all(self, guild_id: int) -> dict[str, str]:
        records = await self.database.fetchall(
            "SELECT key, value FROM guild_setting WHERE guild_id = ?",
            (guild_id,),
        )
        for record in records:
            self._values[(guild_id, record["key"])] = record["value"]
        return {record["key"]: record["value"] for record in records}

    async def guild_prefix(self, guild_id: int | None) -> str | None:
        if guild_id is None:
            return None
        if guild_id in self._guild_prefixes:
            return self._guild_prefixes[guild_id]

        record = await self.database.fetchone(
            "SELECT prefix FROM guild_prefix WHERE guild_id = ?", (guild_id,)
        )
        if record is None:
            return None

        self._guild_prefixes[guild_id] = record["prefix"]
        return record["prefix"]

    async def set_guild_prefix(self, guild_id: int, prefix: str) -> None:
        await self.database.execute(
            """
            INSERT INTO guild_prefix (guild_id, prefix) VALUES (?, ?)
            ON CONFLICT (guild_id) DO UPDATE SET prefix = excluded.prefix
            """,
            (guild_id, prefix),
        )
        self._guild_prefixes[guild_id] = prefix

    async def clear_guild_prefix(self, guild_id: int) -> None:
        await self.database.execute(
            "DELETE FROM guild_prefix WHERE guild_id = ?", (guild_id,)
        )
        self._guild_prefixes.pop(guild_id, None)

    async def user_prefix(self, user_id: int) -> str | None:
        if user_id in self._user_prefixes:
            return self._user_prefixes[user_id]

        record = await self.database.fetchone(
            "SELECT prefix FROM user_prefix WHERE user_id = ?", (user_id,)
        )
        if record is None:
            return None

        self._user_prefixes[user_id] = record["prefix"]
        return record["prefix"]

    async def set_user_prefix(self, user_id: int, prefix: str) -> None:
        await self.database.execute(
            """
            INSERT INTO user_prefix (user_id, prefix) VALUES (?, ?)
            ON CONFLICT (user_id) DO UPDATE SET prefix = excluded.prefix
            """,
            (user_id, prefix),
        )
        self._user_prefixes[user_id] = prefix

    async def clear_user_prefix(self, user_id: int) -> None:
        await self.database.execute(
            "DELETE FROM user_prefix WHERE user_id = ?", (user_id,)
        )
        self._user_prefixes.pop(user_id, None)
