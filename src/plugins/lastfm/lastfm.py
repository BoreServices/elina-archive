import asyncio
import json
import math
import os
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

import rum
from rum import ui
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.ui.embed import ACCENT_COLOUR, card

API_URL = "https://ws.audioscrobbler.com/2.0/"
PAGE_SIZE = 1000
MAX_PAGES = 10
PAGE_ENTRIES = 10

PERIODS = {
    "overall": "overall",
    "all": "overall",
    "w": "7day",
    "week": "7day",
    "weekly": "7day",
    "m": "1month",
    "month": "1month",
    "monthly": "1month",
    "3m": "3month",
    "6m": "6month",
    "y": "12month",
    "year": "12month",
    "yearly": "12month",
}

PERIOD_LABELS = {
    "overall": "overall",
    "7day": "weekly",
    "1month": "monthly",
    "3month": "past 3 months",
    "6month": "past 6 months",
    "12month": "yearly",
}


def _request(method: str, **parameters: str) -> dict:
    api_key = os.environ.get("LASTFM_API_KEY", "")
    if not api_key:
        raise commands.CommandError(
            "Last.fm is not configured, set LASTFM_API_KEY."
        )

    query = urlencode(
        {
            "method": method,
            "api_key": api_key,
            "format": "json",
            "autocorrect": 1,
            **parameters,
        }
    )

    try:
        with urlopen(f"{API_URL}?{query}", timeout=20) as response:
            payload = json.load(response)
    except HTTPError as error:
        if error.code == 404:
            raise commands.CommandError("Last.fm user not found.") from error
        if error.code == 403:
            raise commands.CommandError(
                "That Last.fm profile is not public."
            ) from error
        raise commands.CommandError("Last.fm is unavailable.") from error

    if "error" in payload:
        raise commands.CommandError(str(payload.get("message", "Last.fm error.")))

    return payload


async def _get(method: str, **parameters: str) -> dict:
    return await asyncio.to_thread(_request, method, **parameters)


def _image(source: dict | None) -> str | None:
    images = (source or {}).get("image") or []
    for image in reversed(images):
        if image.get("#text"):
            return image["#text"]
    return None


def _plural(count: int, word: str = "play") -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def _pages(entries: list[str], title: str) -> list[str]:
    return [
        f"## {title}\n" + "\n".join(entries[index : index + PAGE_ENTRIES])
        for index in range(0, len(entries), PAGE_ENTRIES)
    ]


def _timeframe(text: str) -> tuple[str, str]:
    parts = text.split()
    if parts:
        period = PERIODS.get(parts[-1].lower())
        if period:
            return " ".join(parts[:-1]).strip(), period
    return text.strip(), "overall"


async def _split_member(
    context: ElinaContext, text: str
) -> tuple[rum.Member | None, str]:
    token, _, rest = text.strip().partition(" ")

    if token.startswith("<@") or token.isdigit():
        try:
            member = await commands.MemberConverter().convert(context, token)
        except commands.BadArgument:
            pass
        else:
            return member, rest.strip()

    return None, text.strip()


def _art_card(
    title: str,
    subtitle: str,
    image: str | None,
    details: list[str],
    footer: str | None = None,
) -> ui.DesignerView:
    header: list[ui.Item] = [ui.TextDisplay(f"## {title}")]
    if subtitle:
        header.append(ui.TextDisplay(subtitle))

    if image:
        section = ui.Section(*header, accessory=ui.Thumbnail(image))
    else:
        section = ui.Section(*header)

    block = ui.Container(
        section,
        ui.Separator(spacing=rum.SeparatorSpacingSize.small),
        ui.TextDisplay("\n".join(details)),
        colour=ACCENT_COLOUR,
    )
    if footer:
        block.add_item(ui.Separator(spacing=rum.SeparatorSpacingSize.small))
        block.add_item(ui.TextDisplay(footer))

    return ui.DesignerView(block, timeout=None, store=False)


class Lastfm(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _account(
        self, context: ElinaContext, member: rum.Member | None = None
    ) -> tuple[rum.Member, str]:
        target = member or context.author
        record = await self.bot.database.fetchone(
            "SELECT username FROM lastfm_config WHERE user_id = ?",
            (target.id,),
        )

        if record is None:
            if target == context.author:
                raise commands.CommandError(
                    f"You haven't set your Last.fm account yet, use `{context.clean_prefix}lastfm set <username>`."
                )
            raise commands.CommandError(
                f"{target.display_name} hasn't set their Last.fm account yet."
            )

        return target, record["username"]

    async def _search_artist(self, query: str) -> str:
        payload = await _get("artist.search", artist=query, limit=1)
        matches = (
            payload.get("results", {}).get("artistmatches", {}).get("artist")
        )
        if not matches:
            raise commands.CommandError(f"Last.fm artist **{query}** not found.")
        return matches[0]["name"]

    async def _search_album(self, query: str) -> dict:
        payload = await _get("album.search", album=query, limit=1)
        matches = (
            payload.get("results", {}).get("albummatches", {}).get("album")
        )
        if not matches:
            raise commands.CommandError(f"Last.fm album **{query}** not found.")
        return matches[0]

    async def _search_track(self, query: str) -> dict:
        payload = await _get("track.search", track=query, limit=1)
        matches = (
            payload.get("results", {}).get("trackmatches", {}).get("track")
        )
        if not matches:
            raise commands.CommandError(f"Last.fm track **{query}** not found.")
        return matches[0]

    async def _user_info(self, username: str) -> dict:
        payload = await _get("user.getInfo", user=username)
        return payload["user"]

    async def _index_library(
        self, context: ElinaContext, username: str
    ) -> list[str]:
        user = await self._user_info(username)
        progress: list[str] = []

        for library, method, key, count_key in (
            ("artist", "user.getTopArtists", "artist", "artist_count"),
            ("album", "user.getTopAlbums", "album", "album_count"),
            ("track", "user.getTopTracks", "track", "track_count"),
        ):
            total = int(user.get(count_key) or 0)
            pages = min(max(1, math.ceil(total / PAGE_SIZE)), MAX_PAGES)

            items = []
            for page in range(1, pages + 1):
                payload = await _get(
                    method,
                    user=username,
                    limit=PAGE_SIZE,
                    page=page,
                )
                section = payload.get(f"top{library}s", {}).get(key) or []
                if isinstance(section, dict):
                    section = [section]
                items.extend(section)

                if len(section) < PAGE_SIZE:
                    break

            await self.bot.database.execute(
                f"DELETE FROM lastfm_{library} WHERE user_id = ?",
                (context.author.id,),
            )
            progress.append(f"`{len(items):,}` {library}s")
            if not items:
                continue

            if library == "artist":
                await self.bot.database.executemany(
                    """
                    INSERT OR REPLACE INTO lastfm_artist (
                        user_id, username, artist, plays
                    ) VALUES (?, ?, ?, ?)
                    """,
                    [
                        (
                            context.author.id,
                            username,
                            item["name"],
                            int(item.get("playcount") or 0),
                        )
                        for item in items
                    ],
                )
            elif library == "album":
                await self.bot.database.executemany(
                    """
                    INSERT OR REPLACE INTO lastfm_album (
                        user_id, username, artist, album, plays
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            context.author.id,
                            username,
                            item["artist"]["name"],
                            item["name"],
                            int(item.get("playcount") or 0),
                        )
                        for item in items
                    ],
                )
            else:
                await self.bot.database.executemany(
                    """
                    INSERT OR REPLACE INTO lastfm_track (
                        user_id, username, artist, track, plays
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            context.author.id,
                            username,
                            item["artist"]["name"],
                            item["name"],
                            int(item.get("playcount") or 0),
                        )
                        for item in items
                    ],
                )

        await self.bot.database.execute(
            "UPDATE lastfm_config SET indexed_at = ? WHERE user_id = ?",
            (int(time.time()), context.author.id),
        )
        return progress

    async def _claim_crown(
        self, context: ElinaContext, member: rum.Member, artist: str
    ) -> str:
        record = await self.bot.database.fetchone(
            "SELECT user_id FROM lastfm_crown WHERE guild_id = ? AND artist = ?",
            (context.guild.id, artist),
        )
        previous = (
            context.guild.get_member(record["user_id"]) if record else None
        )

        await self.bot.database.execute(
            """
            INSERT INTO lastfm_crown (guild_id, artist, user_id, claimed_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (guild_id, artist) DO UPDATE SET
                user_id = excluded.user_id,
                claimed_at = excluded.claimed_at
            """,
            (context.guild.id, artist, member.id, int(time.time())),
        )

        if previous == member:
            return ""
        if previous:
            return f"{member.mention} took the crown from {previous.mention} for **{artist}**."
        return f"{member.mention} claimed the crown for **{artist}**."

    @commands.command(name="nowplaying", aliases=["now", "np", "fm"])
    async def nowplaying(
        self, context: ElinaContext, *, member: str = ""
    ) -> None:
        target, _ = await _split_member(context, member)
        target, username = await self._account(context, target)

        info, recent = await asyncio.gather(
            self._user_info(username),
            _get("user.getRecentTracks", user=username, limit=1, extended=1),
        )
        tracks = recent.get("recenttracks", {}).get("track") or []
        if isinstance(tracks, dict):
            tracks = [tracks]
        if not tracks:
            await context.warn(f"**{username}** hasn't scrobbled anything yet.")
            return

        track = tracks[0]
        now_playing = (track.get("@attr") or {}).get("nowplaying") == "true"
        artist = track.get("artist", {}).get("#text", "Unknown artist")
        album = track.get("album", {}).get("#text")
        plays = 0

        try:
            details = await _get(
                "track.getInfo",
                artist=artist,
                track=track["name"],
                username=username,
            )
            plays = int(details["track"].get("userplaycount") or 0)
        except commands.CommandError:
            pass

        lines = [
            f"**Track**: [**{track['name']}**]({track['url']})",
            f"**Artist**: **{artist}**",
        ]
        if album:
            lines.append(f"**Album**: {album}")
        if track.get("date", {}).get("#text"):
            lines.append(f"**Played**: {track['date']['#text']}")

        await context.show(
            _art_card(
                "Now Playing" if now_playing else "Last Played",
                "",
                _image(track),
                lines,
                f"**Plays**: `{plays:,}` · **Scrobbles**: `{int(info['playcount']):,}`\n"
                f"-# {username}",
            )
        )

    @commands.group(name="lastfm", aliases=["lfm", "lf"], invoke_without_command=True)
    async def lastfm(self, context: ElinaContext) -> None:
        await context.send_group_help(self.lastfm)

    @lastfm.command(name="set", aliases=["connect", "login"])
    async def lastfm_set(
        self, context: ElinaContext, username: str | None = None
    ) -> None:
        if not username:
            await context.warn(
                f"Usage: `{context.clean_prefix}lastfm set <username>`"
            )
            return

        user = await self._user_info(username)
        await self.bot.database.execute(
            """
            INSERT INTO lastfm_config (user_id, username, indexed_at)
            VALUES (?, ?, 0)
            ON CONFLICT (user_id) DO UPDATE SET
                username = excluded.username,
                indexed_at = 0
            """,
            (context.author.id, user["name"]),
        )

        index_message = await context.reply(
            "-# indexing your library...",
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )
        progress = await self._index_library(context, user["name"])
        await index_message.edit(
            content=f"-# indexed {' · '.join(progress)}"
        )
        await context.approve(
            f"Set your Last.fm account to **{user['name']}**."
        )

    @lastfm.command(name="index", aliases=["refresh", "update"])
    async def lastfm_index(self, context: ElinaContext) -> None:
        _, username = await self._account(context)
        progress = await self._index_library(context, username)
        await context.approve(f"Refreshed your library, {' · '.join(progress)}.")

    @lastfm.command(
        name="recent",
        aliases=["recenttracks", "recentlyplayed", "recently", "recentfor"],
    )
    async def lastfm_recent(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        target, _ = await _split_member(context, query)
        target, username = await self._account(context, target)

        payload = await _get("user.getRecentTracks", user=username, limit=100)
        tracks = payload.get("recenttracks", {}).get("track") or []
        if isinstance(tracks, dict):
            tracks = [tracks]
        if not tracks:
            await context.warn(f"**{username}** hasn't scrobbled anything yet.")
            return

        entries = [
            f"`{index}` [**{track['name']}**]({track['url']}) by **{track['artist']['#text']}**"
            for index, track in enumerate(tracks, start=1)
        ]
        await context.paginate(
            _pages(entries, f"{username}'s Recent Tracks")
        )

    @lastfm.command(name="favorites", aliases=["favs", "loved", "loves", "likes"])
    async def lastfm_favorites(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        target, _ = await _split_member(context, query)
        target, username = await self._account(context, target)

        payload = await _get("user.getLovedTracks", user=username, limit=100)
        tracks = payload.get("lovedtracks", {}).get("track") or []
        if isinstance(tracks, dict):
            tracks = [tracks]
        if not tracks:
            await context.warn(f"**{username}** hasn't loved any tracks yet.")
            return

        entries = [
            f"`{index}` [**{track['name']}**]({track['url']}) by **{track['artist']['name']}**"
            for index, track in enumerate(tracks, start=1)
        ]
        await context.paginate(_pages(entries, f"{username}'s Loved Tracks"))

    @lastfm.command(
        name="topartists", aliases=["topartist", "artists", "tar", "ta"]
    )
    async def lastfm_topartists(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        target, remaining = await _split_member(context, query)
        remaining, period = _timeframe(remaining)
        target, username = await self._account(context, target)

        payload = await _get(
            "user.getTopArtists",
            user=username,
            period=period,
            limit=100,
        )
        artists = payload.get("topartists", {}).get("artist") or []
        if isinstance(artists, dict):
            artists = [artists]
        if not artists:
            await context.warn(
                f"**{username}** hasn't scrobbled any artists in the {PERIOD_LABELS[period]} period."
            )
            return

        entries = [
            f"`{index}` [**{artist['name']}**]({artist['url']}) ({_plural(int(artist['playcount']))})"
            for index, artist in enumerate(artists, start=1)
        ]
        await context.paginate(
            _pages(
                entries,
                f"{username}'s {PERIOD_LABELS[period]} Top Artists",
            )
        )

    @lastfm.command(
        name="topalbums", aliases=["topalbum", "albums", "tab", "tl"]
    )
    async def lastfm_topalbums(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        target, remaining = await _split_member(context, query)
        remaining, period = _timeframe(remaining)
        target, username = await self._account(context, target)

        payload = await _get(
            "user.getTopAlbums",
            user=username,
            period=period,
            limit=100,
        )
        albums = payload.get("topalbums", {}).get("album") or []
        if isinstance(albums, dict):
            albums = [albums]
        if not albums:
            await context.warn(
                f"**{username}** hasn't scrobbled any albums in the {PERIOD_LABELS[period]} period."
            )
            return

        entries = [
            f"`{index}` [**{album['name']}**]({album['url']}) by **{album['artist']['name']}** "
            f"({_plural(int(album['playcount']))})"
            for index, album in enumerate(albums, start=1)
        ]
        await context.paginate(
            _pages(
                entries,
                f"{username}'s {PERIOD_LABELS[period]} Top Albums",
            )
        )

    @lastfm.command(
        name="toptracks", aliases=["toptrack", "tracks", "ttr", "tt"]
    )
    async def lastfm_toptracks(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        target, remaining = await _split_member(context, query)
        remaining, period = _timeframe(remaining)
        target, username = await self._account(context, target)

        payload = await _get(
            "user.getTopTracks",
            user=username,
            period=period,
            limit=100,
        )
        tracks = payload.get("toptracks", {}).get("track") or []
        if isinstance(tracks, dict):
            tracks = [tracks]
        if not tracks:
            await context.warn(
                f"**{username}** hasn't scrobbled any tracks in the {PERIOD_LABELS[period]} period."
            )
            return

        entries = [
            f"`{index}` [**{track['name']}**]({track['url']}) by **{track['artist']['name']}** "
            f"({_plural(int(track['playcount']))})"
            for index, track in enumerate(tracks, start=1)
        ]
        await context.paginate(
            _pages(
                entries,
                f"{username}'s {PERIOD_LABELS[period]} Top Tracks",
            )
        )

    @lastfm.command(name="artist", aliases=["playsartist", "playsa", "plays"])
    async def lastfm_artist(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        target, search = await _split_member(context, query)
        target, username = await self._account(context, target)
        if not search:
            raise commands.CommandError("Provide an artist name.")

        artist = await self._search_artist(search)
        payload = await _get("artist.getInfo", artist=artist, username=username)
        info = payload["artist"]
        plays = int(info.get("stats", {}).get("userplaycount") or 0)

        if plays == 0:
            await context.warn(
                f"**{username}** hasn't scrobbled **{artist}**."
            )
            return

        listeners = int(info.get("stats", {}).get("listeners") or 0)
        await context.show(
            _art_card(
                artist,
                f"### {_plural(plays)}",
                _image(info),
                [f"**Listeners**: `{listeners:,}`", f"**Scrobbles**: `{int(info['stats']['playcount']):,}`"],
                f"-# {username}",
            )
        )

    @lastfm.command(name="album", aliases=["playsalbum", "playsal"])
    async def lastfm_album(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        target, search = await _split_member(context, query)
        target, username = await self._account(context, target)
        if not search:
            raise commands.CommandError("Provide an album name.")

        match = await self._search_album(search)
        record = await self.bot.database.fetchone(
            """
            SELECT plays FROM lastfm_album
            WHERE user_id = ? AND artist = ? AND album = ?
            """,
            (target.id, match["artist"], match["name"]),
        )
        plays = record["plays"] if record else 0

        if plays == 0:
            await context.warn(
                f"**{username}** hasn't scrobbled **{match['name']}** by **{match['artist']}** "
                f"(run `{context.clean_prefix}lastfm index` if this is wrong)."
            )
            return

        payload = await _get(
            "album.getInfo", album=match["name"], artist=match["artist"]
        )
        info = payload.get("album", {})
        await context.show(
            _art_card(
                match["name"],
                f"by **{match['artist']}**",
                _image(info) or _image(match),
                [f"**Your plays**: `{plays:,}`"],
                f"-# {username}",
            )
        )

    @lastfm.command(name="track", aliases=["playstrack", "playst", "song"])
    async def lastfm_track(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        target, search = await _split_member(context, query)
        target, username = await self._account(context, target)
        if not search:
            raise commands.CommandError("Provide a track name.")

        match = await self._search_track(search)
        payload = await _get(
            "track.getInfo",
            artist=match["artist"],
            track=match["name"],
            username=username,
        )
        info = payload["track"]
        plays = int(info.get("userplaycount") or 0)

        if plays == 0:
            await context.warn(
                f"**{username}** hasn't scrobbled **{match['name']}** by **{match['artist']}**."
            )
            return

        await context.show(
            _art_card(
                match["name"],
                f"by **{match['artist']}**",
                _image(info) or _image(match),
                [f"**Your plays**: `{plays:,}`", f"**Listeners**: `{int(info.get('listeners') or 0):,}`"],
                f"-# {username}",
            )
        )

    @lastfm.command(name="overview", aliases=["ov"])
    async def lastfm_overview(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        target, search = await _split_member(context, query)
        target, username = await self._account(context, target)
        if not search:
            raise commands.CommandError("Provide an artist name.")

        artist = await self._search_artist(search)
        albums = await self.bot.database.fetchall(
            """
            SELECT album, plays FROM lastfm_album
            WHERE user_id = ? AND artist = ?
            ORDER BY plays DESC LIMIT 5
            """,
            (target.id, artist),
        )
        tracks = await self.bot.database.fetchall(
            """
            SELECT track, plays FROM lastfm_track
            WHERE user_id = ? AND artist = ?
            ORDER BY plays DESC LIMIT 5
            """,
            (target.id, artist),
        )

        if not albums and not tracks:
            await context.warn(
                f"No indexed albums or tracks for **{artist}**, run "
                f"`{context.clean_prefix}lastfm index` first."
            )
            return

        payload = await _get("artist.getInfo", artist=artist, username=username)
        info = payload["artist"]
        details = [
            f"**Plays**: `{int(info['stats'].get('userplaycount') or 0):,}`"
        ]
        if albums:
            details.append(
                "**Albums**\n"
                + "\n".join(
                    f"`{index}` **{row['album']}** ({_plural(row['plays'])})"
                    for index, row in enumerate(albums, start=1)
                )
            )
        if tracks:
            details.append(
                "**Tracks**\n"
                + "\n".join(
                    f"`{index}` **{row['track']}** ({_plural(row['plays'])})"
                    for index, row in enumerate(tracks, start=1)
                )
            )

        await context.show(
            _art_card(
                artist,
                f"### {username}'s overview",
                _image(info),
                details,
            )
        )

    @lastfm.command(name="crown")
    async def lastfm_crown(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        if context.guild is None:
            await context.warn("This command only works in a server.")
            return
        if not query:
            raise commands.CommandError("Provide an artist name.")

        artist = await self._search_artist(query)
        record = await self.bot.database.fetchone(
            """
            SELECT user_id, claimed_at FROM lastfm_crown
            WHERE guild_id = ? AND artist = ?
            """,
            (context.guild.id, artist),
        )
        member = context.guild.get_member(record["user_id"]) if record else None

        if record is None or member is None:
            await context.warn(
                f"Nobody has claimed the crown for **{artist}** yet, use "
                f"`{context.clean_prefix}lastfm whoknows {artist}`."
            )
            return

        plays = await self.bot.database.fetchone(
            """
            SELECT plays FROM lastfm_artist
            WHERE user_id = ? AND artist = ?
            """,
            (member.id, artist),
        )
        await context.show(
            card(
                f"## {artist}\n"
                f"{member.mention} holds the crown with "
                f"**{plays['plays'] if plays else 0:,}** plays.\n"
                f"-# claimed <t:{record['claimed_at']}:R>"
            )
        )

    @lastfm.command(name="crowns")
    async def lastfm_crowns(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        if context.guild is None:
            await context.warn("This command only works in a server.")
            return

        target, _ = await _split_member(context, query)
        target, username = await self._account(context, target)

        records = await self.bot.database.fetchall(
            """
            SELECT crown.artist, artist.plays
            FROM lastfm_crown crown
            LEFT JOIN lastfm_artist artist
                ON artist.user_id = crown.user_id
                AND artist.artist = crown.artist
            WHERE crown.guild_id = ? AND crown.user_id = ?
            ORDER BY artist.plays DESC
            """,
            (context.guild.id, target.id),
        )
        if not records:
            await context.warn(f"**{username}** hasn't claimed any crowns yet.")
            return

        entries = [
            f"`{index}` **{record['artist']}** ({_plural(record['plays'] or 0)})"
            for index, record in enumerate(records, start=1)
        ]
        await context.paginate(_pages(entries, f"{username}'s Crowns"))

    @lastfm.command(name="mostcrowns", aliases=["mc"])
    async def lastfm_mostcrowns(self, context: ElinaContext) -> None:
        if context.guild is None:
            await context.warn("This command only works in a server.")
            return

        records = await self.bot.database.fetchall(
            """
            SELECT crown.user_id, COUNT(*) AS crowns,
                   (SELECT username FROM lastfm_config
                    WHERE user_id = crown.user_id) AS username
            FROM lastfm_crown crown
            WHERE crown.guild_id = ?
            GROUP BY crown.user_id
            ORDER BY crowns DESC
            """,
            (context.guild.id,),
        )

        entries = [
            f"`{index}` {member.mention} "
            f"(**{record['crowns']:,}** crown{'s' if record['crowns'] != 1 else ''}) "
            f"-[last.fm](https://last.fm/user/{record['username']})"
            for index, record in enumerate(records, start=1)
            if (member := context.guild.get_member(record["user_id"]))
        ]
        if not entries:
            await context.warn("Nobody has claimed any crowns yet.")
            return

        await context.paginate(_pages(entries, "Most Crowns"))

    @lastfm.command(name="whoknows", aliases=["wk"])
    async def lastfm_whoknows(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        if context.guild is None:
            await context.warn("This command only works in a server.")
            return
        if not query:
            raise commands.CommandError("Provide an artist name.")

        artist = await self._search_artist(query)
        records = await self.bot.database.fetchall(
            """
            SELECT user_id, username, plays FROM lastfm_artist
            WHERE artist = ? ORDER BY plays DESC LIMIT 100
            """,
            (artist,),
        )

        listeners = [
            (member, record["plays"])
            for record in records
            if (member := context.guild.get_member(record["user_id"]))
        ]
        if not listeners:
            await context.warn(
                f"Nobody in this server has listened to **{artist}** yet."
            )
            return

        entries: list[str] = []
        for index, (member, plays) in enumerate(listeners, start=1):
            rank = (
                "👑"
                if index == 1 and len(listeners) > 1 and plays >= 5
                else f"`{index}`"
            )
            entries.append(f"{rank} {member.mention} has {_plural(plays)}")

        if entries[0].startswith("👑"):
            notice = await self._claim_crown(context, listeners[0][0], artist)
            if notice:
                entries.append(f"\n-# {notice}")

        await context.paginate(_pages(entries, f"Who knows {artist}?"))

    @lastfm.command(name="wkalbum", aliases=["whoknowsalbum", "wka"])
    async def lastfm_wkalbum(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        if context.guild is None:
            await context.warn("This command only works in a server.")
            return
        if not query:
            raise commands.CommandError("Provide an album name.")

        match = await self._search_album(query)
        records = await self.bot.database.fetchall(
            """
            SELECT user_id, username, plays FROM lastfm_album
            WHERE artist = ? AND album = ?
            ORDER BY plays DESC LIMIT 100
            """,
            (match["artist"], match["name"]),
        )

        entries = [
            f"`{index}` {member.mention} has {_plural(record['plays'])}"
            for index, record in enumerate(records, start=1)
            if (member := context.guild.get_member(record["user_id"]))
        ]
        if not entries:
            await context.warn(
                f"Nobody in this server has listened to **{match['name']}** by **{match['artist']}** yet."
            )
            return

        await context.paginate(
            _pages(entries, f"Who knows {match['name']} by {match['artist']}?")
        )

    @lastfm.command(name="wktrack", aliases=["whoknowstrack", "wkt"])
    async def lastfm_wktrack(
        self, context: ElinaContext, *, query: str = ""
    ) -> None:
        if context.guild is None:
            await context.warn("This command only works in a server.")
            return
        if not query:
            raise commands.CommandError("Provide a track name.")

        match = await self._search_track(query)
        records = await self.bot.database.fetchall(
            """
            SELECT user_id, username, plays FROM lastfm_track
            WHERE artist = ? AND track = ?
            ORDER BY plays DESC LIMIT 100
            """,
            (match["artist"], match["name"]),
        )

        entries = [
            f"`{index}` {member.mention} has {_plural(record['plays'])}"
            for index, record in enumerate(records, start=1)
            if (member := context.guild.get_member(record["user_id"]))
        ]
        if not entries:
            await context.warn(
                f"Nobody in this server has listened to **{match['name']}** by **{match['artist']}** yet."
            )
            return

        await context.paginate(
            _pages(entries, f"Who knows {match['name']} by {match['artist']}?")
        )

    @lastfm.command(name="taste", aliases=["compare", "match"])
    async def lastfm_taste(
        self, context: ElinaContext, *, member: str = ""
    ) -> None:
        target, _ = await _split_member(context, member)
        if target is None or target == context.author:
            await context.warn("Mention a member to compare taste with.")
            return

        _, author_username = await self._account(context)
        _, target_username = await self._account(context, target)

        records = await self.bot.database.fetchall(
            """
            SELECT author.artist, author.plays AS author_plays,
                   member.plays AS member_plays
            FROM lastfm_artist author
            JOIN lastfm_artist member ON member.artist = author.artist
            WHERE author.user_id = ? AND member.user_id = ?
            ORDER BY author.plays DESC
            """,
            (context.author.id, target.id),
        )
        if not records:
            await context.warn(
                f"You don't share any indexed artists with {target.mention}, "
                f"run `{context.clean_prefix}lastfm index` first."
            )
            return

        counts = await self.bot.database.fetchall(
            """
            SELECT user_id, COUNT(*) AS artists FROM lastfm_artist
            WHERE user_id IN (?, ?) GROUP BY user_id
            """,
            (context.author.id, target.id),
        )
        largest = max((row["artists"] for row in counts), default=len(records))
        lines = []

        for record in records[:10]:
            symbol = (
                ">"
                if record["author_plays"] > record["member_plays"]
                else "<"
                if record["author_plays"] < record["member_plays"]
                else "="
            )
            lines.append(
                f"{record['artist'][:20]:<20} {record['author_plays']:,} {symbol} {record['member_plays']:,}"
            )

        await context.show(
            card(
                f"## Taste Comparison\n"
                f"{context.author.mention} and {target.mention} share "
                f"**{len(records):,}** artists (`{len(records) / largest:.2%}`).\n"
                f"```\n" + "\n".join(lines) + "\n```"
            )
        )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Lastfm(bot))
