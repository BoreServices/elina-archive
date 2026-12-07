import asyncio
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import libsql

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class Database:
    def __init__(self, url: str, auth_token: str = "") -> None:
        self.url = url
        self.auth_token = auth_token
        self._connection: libsql.Connection

    async def connect(self) -> None:
        if self.url.startswith("file:"):
            Path(self.url.removeprefix("file:")).parent.mkdir(
                parents=True, exist_ok=True
            )

        self._connection = libsql.connect(
            self.url,
            auth_token=self.auth_token,
            _check_same_thread=False,
        )
        await self._apply_schema()

    async def _apply_schema(self) -> None:
        if not SCHEMA_PATH.exists():
            return

        await asyncio.to_thread(
            self._connection.executescript, SCHEMA_PATH.read_text()
        )

    async def execute(self, query: str, parameters: Sequence[Any] = ()) -> None:
        await asyncio.to_thread(self._connection.execute, query, parameters)
        await asyncio.to_thread(self._connection.commit)

    async def executemany(
        self, query: str, parameters: Sequence[Sequence[Any]] = ()
    ) -> None:
        await asyncio.to_thread(
            self._connection.executemany, query, parameters
        )
        await asyncio.to_thread(self._connection.commit)

    async def fetchone(
        self, query: str, parameters: Sequence[Any] = ()
    ) -> dict[str, Any] | None:
        rows = await self.fetchall(query, parameters)
        return rows[0] if rows else None

    async def fetchall(
        self, query: str, parameters: Sequence[Any] = ()
    ) -> list[dict[str, Any]]:
        cursor = await asyncio.to_thread(
            self._connection.execute, query, parameters
        )
        columns = [column[0] for column in cursor.description or ()]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    async def close(self) -> None:
        await asyncio.to_thread(self._connection.close)
