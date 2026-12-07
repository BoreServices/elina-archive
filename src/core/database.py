from collections.abc import Sequence
from pathlib import Path
from typing import Any

import aiosqlite

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class Database:
    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self._connection: aiosqlite.Connection

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = await aiosqlite.connect(self.path)
        self._connection.row_factory = aiosqlite.Row
        await self._apply_schema()

    async def _apply_schema(self) -> None:
        if not SCHEMA_PATH.exists():
            return

        await self._connection.executescript(SCHEMA_PATH.read_text())
        await self._connection.commit()

    async def execute(self, query: str, parameters: Sequence[Any] = ()) -> None:
        await self._connection.execute(query, parameters)
        await self._connection.commit()

    async def fetchone(
        self, query: str, parameters: Sequence[Any] = ()
    ) -> aiosqlite.Row | None:
        rows = await self._connection.execute_fetchall(query, parameters)
        return rows[0] if rows else None

    async def fetchall(
        self, query: str, parameters: Sequence[Any] = ()
    ) -> list[aiosqlite.Row]:
        return await self._connection.execute_fetchall(query, parameters)

    async def close(self) -> None:
        await self._connection.close()
