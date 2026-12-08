import asyncio
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import libsql

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
PLUGINS_PATH = SCHEMA_PATH.parent.parent / "plugins"


class Database:
    def __init__(self, url: str, auth_token: str = "") -> None:
        self.url = url
        self.auth_token = auth_token
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="elina-database"
        )
        self._connection: libsql.Connection

    async def _run(self, function: Callable[..., Any], *args: Any) -> Any:
        return await asyncio.get_running_loop().run_in_executor(
            self._executor, function, *args
        )

    async def connect(self) -> None:
        if self.url.startswith("file:"):
            Path(self.url.removeprefix("file:")).parent.mkdir(
                parents=True, exist_ok=True
            )

        self._connection = await self._run(
            lambda: libsql.connect(self.url, auth_token=self.auth_token)
        )
        await self._apply_schema()

    async def _apply_schema(self) -> None:
        scripts = [SCHEMA_PATH] if SCHEMA_PATH.exists() else []
        if PLUGINS_PATH.exists():
            scripts.extend(sorted(PLUGINS_PATH.glob("*/schema.sql")))

        for script in scripts:
            await self._run(self._connection.executescript, script.read_text())

    async def execute(self, query: str, parameters: Sequence[Any] = ()) -> None:
        await self._run(self._connection.execute, query, parameters)
        await self._run(self._connection.commit)

    async def executemany(
        self, query: str, parameters: Sequence[Sequence[Any]] = ()
    ) -> None:
        await self._run(self._connection.executemany, query, parameters)
        await self._run(self._connection.commit)

    async def fetchone(
        self, query: str, parameters: Sequence[Any] = ()
    ) -> dict[str, Any] | None:
        rows = await self.fetchall(query, parameters)
        return rows[0] if rows else None

    async def fetchall(
        self, query: str, parameters: Sequence[Any] = ()
    ) -> list[dict[str, Any]]:
        cursor = await self._run(self._connection.execute, query, parameters)
        columns = [column[0] for column in cursor.description or ()]
        rows = await self._run(cursor.fetchall)
        return [dict(zip(columns, row)) for row in rows]

    async def close(self) -> None:
        await self._run(self._connection.close)
        self._executor.shutdown(wait=False)
