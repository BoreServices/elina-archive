from __future__ import annotations

import rum
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.converters import MemberOrUser
from src.core.ui.embed import card

ACTIONS = {
    "awoo": "awoos at",
    "baka": "calls baka",
    "bite": "bites",
    "blush": "blushes at",
    "bonk": "bonks",
    "bored": "is bored with",
    "bully": "bullies",
    "cringe": "cringes at",
    "cry": "cries with",
    "cuddle": "cuddles",
    "dance": "dances with",
    "facepalm": "facepalms at",
    "feed": "feeds",
    "handhold": "holds hands with",
    "handshake": "shakes hands with",
    "happy": "is happy with",
    "highfive": "high-fives",
    "hug": "hugs",
    "kill": "kills",
    "kiss": "kisses",
    "laugh": "laughs with",
    "lick": "licks",
    "lurk": "lurks at",
    "nod": "nods at",
    "nom": "noms",
    "nope": "nopes at",
    "pat": "pats",
    "peck": "pecks",
    "poke": "pokes",
    "pout": "pouts at",
    "punch": "punches",
    "shoot": "shoots",
    "shrug": "shrugs at",
    "sleep": "sleeps with",
    "slap": "slaps",
    "smile": "smiles at",
    "smug": "smugs at",
    "stare": "stares at",
    "think": "thinks about",
    "thumbsup": "gives a thumbs up to",
    "tickle": "tickles",
    "wave": "waves at",
    "wink": "winks at",
    "yawn": "yawns at",
    "yeet": "yeets",
}

EMOJIS = {
    "awoo": "🐺",
    "baka": "😝",
    "bite": "🦷",
    "blush": "😳",
    "bonk": "🔨",
    "bored": "🥱",
    "bully": "😈",
    "cringe": "😬",
    "cry": "😭",
    "cuddle": "🥰",
    "dance": "💃",
    "facepalm": "🤦",
    "feed": "🍰",
    "handhold": "🫱",
    "handshake": "🤝",
    "happy": "😄",
    "highfive": "🙌",
    "hug": "🤗",
    "kill": "🔪",
    "kiss": "😘",
    "laugh": "😂",
    "lick": "👅",
    "lurk": "👀",
    "nod": "🙂",
    "nom": "😋",
    "nope": "🙅",
    "pat": "🫳",
    "peck": "😗",
    "poke": "👉",
    "pout": "😤",
    "punch": "👊",
    "shoot": "🎯",
    "shrug": "🤷",
    "sleep": "😴",
    "slap": "🖐️",
    "smile": "😊",
    "smug": "😏",
    "stare": "👁️",
    "think": "🤔",
    "thumbsup": "👍",
    "tickle": "🪶",
    "wave": "👋",
    "wink": "😉",
    "yawn": "😮‍💨",
    "yeet": "🚀",
}


def ordinal(value: int) -> str:
    if 10 <= value % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
    return f"{value}{suffix}"


class Roleplay(commands.Cog):
    """Perform different actions on other members."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------ helpers

    async def _bump(self, author_id: int, target_id: int, category: str) -> int:
        record = await self.bot.database.fetchone(
            "SELECT amount FROM roleplay WHERE user_id = ? AND target_id = ? AND category = ?",
            (author_id, target_id, category),
        )
        if record is None:
            await self.bot.database.execute(
                "INSERT INTO roleplay (user_id, target_id, category, amount) VALUES (?, ?, ?, 1)",
                (author_id, target_id, category),
            )
            return 1

        amount = record["amount"] + 1
        await self.bot.database.execute(
            "UPDATE roleplay SET amount = ? WHERE user_id = ? AND target_id = ? AND category = ?",
            (amount, author_id, target_id, category),
        )
        return amount

    async def _action(
        self, ctx: ElinaContext, member: rum.Member | rum.User | None, category: str
    ) -> None:
        target = member or ctx.author
        amount = 0
        if target.id != ctx.author.id:
            amount = await self._bump(ctx.author.id, target.id, category)

        target_text = "themselves" if target.id == ctx.author.id else target.mention
        suffix = f" for the **{ordinal(amount)}** time" if amount else ""
        title = category.replace("_", " ").title()

        await ctx.show(
            card(
                f"## {EMOJIS[category]} {title}\n"
                f"**{ctx.author.mention}** {ACTIONS[category]} **{target_text}**{suffix}"
            )
        )

    # ------------------------------------------------------------------ actions

    @commands.command(name="awoo")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def awoo(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Awoo at someone."""
        await self._action(ctx, member, "awoo")

    @commands.command(name="baka")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def baka(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Call someone a baka."""
        await self._action(ctx, member, "baka")

    @commands.command(name="bite")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def bite(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Bite someone."""
        await self._action(ctx, member, "bite")

    @commands.command(name="blush")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def blush(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Blush at someone."""
        await self._action(ctx, member, "blush")

    @commands.command(name="bonk")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def bonk(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Bonk someone."""
        await self._action(ctx, member, "bonk")

    @commands.command(name="bored")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def bored(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Be bored with someone."""
        await self._action(ctx, member, "bored")

    @commands.command(name="bully")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def bully(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Bully someone."""
        await self._action(ctx, member, "bully")

    @commands.command(name="cringe")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def cringe(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Cringe at someone."""
        await self._action(ctx, member, "cringe")

    @commands.command(name="cry")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def cry(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Cry with someone."""
        await self._action(ctx, member, "cry")

    @commands.command(name="cuddle")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def cuddle(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Cuddle someone."""
        await self._action(ctx, member, "cuddle")

    @commands.command(name="dance")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def dance(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Dance with someone."""
        await self._action(ctx, member, "dance")

    @commands.command(name="facepalm")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def facepalm(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Facepalm at someone."""
        await self._action(ctx, member, "facepalm")

    @commands.command(name="feed")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def feed(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Feed someone."""
        await self._action(ctx, member, "feed")

    @commands.command(name="handhold")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def handhold(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Hold hands with someone."""
        await self._action(ctx, member, "handhold")

    @commands.command(name="handshake")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def handshake(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Shake hands with someone."""
        await self._action(ctx, member, "handshake")

    @commands.command(name="happy")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def happy(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Be happy with someone."""
        await self._action(ctx, member, "happy")

    @commands.command(name="highfive")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def highfive(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Highfive someone."""
        await self._action(ctx, member, "highfive")

    @commands.command(name="hug")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def hug(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Hug someone."""
        await self._action(ctx, member, "hug")

    @commands.command(name="kill")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def kill(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Kill someone."""
        await self._action(ctx, member, "kill")

    @commands.command(name="kiss")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def kiss(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Kiss someone."""
        await self._action(ctx, member, "kiss")

    @commands.command(name="laugh")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def laugh(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Laugh with someone."""
        await self._action(ctx, member, "laugh")

    @commands.command(name="lick")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def lick(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Lick someone."""
        await self._action(ctx, member, "lick")

    @commands.command(name="lurk")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def lurk(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Lurk at someone."""
        await self._action(ctx, member, "lurk")

    @commands.command(name="nod")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def nod(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Nod at someone."""
        await self._action(ctx, member, "nod")

    @commands.command(name="nom")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def nom(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Nom someone."""
        await self._action(ctx, member, "nom")

    @commands.command(name="nope")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def nope(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Nope at someone."""
        await self._action(ctx, member, "nope")

    @commands.command(name="pat")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def pat(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Pat someone."""
        await self._action(ctx, member, "pat")

    @commands.command(name="peck")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def peck(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Peck someone."""
        await self._action(ctx, member, "peck")

    @commands.command(name="poke")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def poke(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Poke someone."""
        await self._action(ctx, member, "poke")

    @commands.command(name="pout")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def pout(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Pout at someone."""
        await self._action(ctx, member, "pout")

    @commands.command(name="punch")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def punch(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Punch someone."""
        await self._action(ctx, member, "punch")

    @commands.command(name="shoot")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def shoot(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Shoot someone."""
        await self._action(ctx, member, "shoot")

    @commands.command(name="shrug")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def shrug(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Shrug at someone."""
        await self._action(ctx, member, "shrug")

    @commands.command(name="sleep")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def sleep(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Sleep with someone."""
        await self._action(ctx, member, "sleep")

    @commands.command(name="slap")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def slap(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Slap someone."""
        await self._action(ctx, member, "slap")

    @commands.command(name="smile")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def smile(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Smile at someone."""
        await self._action(ctx, member, "smile")

    @commands.command(name="smug")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def smug(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Smug at someone."""
        await self._action(ctx, member, "smug")

    @commands.command(name="stare")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def stare(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Stare at someone."""
        await self._action(ctx, member, "stare")

    @commands.command(name="think")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def think(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Think about someone."""
        await self._action(ctx, member, "think")

    @commands.command(name="thumbsup")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def thumbsup(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Give someone a thumbs up."""
        await self._action(ctx, member, "thumbsup")

    @commands.command(name="tickle")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def tickle(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Tickle someone."""
        await self._action(ctx, member, "tickle")

    @commands.command(name="wave")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def wave(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Wave to someone."""
        await self._action(ctx, member, "wave")

    @commands.command(name="wink")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def wink(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Wink at someone."""
        await self._action(ctx, member, "wink")

    @commands.command(name="yawn")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def yawn(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Yawn someone."""
        await self._action(ctx, member, "yawn")

    @commands.command(name="yeet")
    @commands.cooldown(15, 60, commands.BucketType.member)
    async def yeet(self, ctx: ElinaContext, member: MemberOrUser = None) -> None:
        """Yeet someone."""
        await self._action(ctx, member, "yeet")


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Roleplay(bot))
