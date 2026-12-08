from __future__ import annotations

import random
import time
from datetime import timedelta
from pathlib import Path

import rum
from rum import ui
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.converters import MemberOrUser
from src.core.formatting import format_timespan
from src.core.ui.embed import card, container

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

MIN_BET = 100
DAILY_GAMBLE_LIMIT = 1_000_000
STARTING_WALLET = 1000
STARTING_BANK_CAPACITY = 10_000
DAILY_REWARD = 1000
DAILY_STREAK_BONUS = 100
DAILY_MAX_BONUS = 1000
WORK_COOLDOWN = 3600
INTEREST_COOLDOWN = 86400
INTEREST_RATE = 0.01
ROB_SUCCESS = 0.4
ROB_COOLDOWN = 1800
BEG_COOLDOWN = 120

REQUIRED_TABLES = (
    "economy",
    "economy_job",
    "economy_ledger",
    "shop_items",
    "user_items",
)

# The workspace can be shared with other plugin ports, so the tables our
# commands need are also kept here as a fallback in case schema.sql is
# replaced while we are running.
FALLBACK_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS economy ("
    "user_id INTEGER PRIMARY KEY, wallet INTEGER NOT NULL DEFAULT 0, "
    "bank INTEGER NOT NULL DEFAULT 0, gems INTEGER NOT NULL DEFAULT 0, "
    "bank_capacity INTEGER NOT NULL DEFAULT 10000, last_daily INTEGER, "
    "daily_streak INTEGER NOT NULL DEFAULT 0, last_interest INTEGER, "
    "win_streak INTEGER NOT NULL DEFAULT 0, daily_gambled INTEGER NOT NULL DEFAULT 0, "
    "daily_gambled_at INTEGER NOT NULL DEFAULT 0, started INTEGER NOT NULL DEFAULT 0, "
    "created_at INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS economy_job ("
    "user_id INTEGER PRIMARY KEY, current_job TEXT, "
    "job_level INTEGER NOT NULL DEFAULT 1, job_experience INTEGER NOT NULL DEFAULT 0, "
    "last_work INTEGER)",
    "CREATE TABLE IF NOT EXISTS economy_ledger ("
    "transaction_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, "
    "type TEXT NOT NULL, amount INTEGER NOT NULL, created_at INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS shop_items ("
    "item_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, "
    "description TEXT NOT NULL, price INTEGER NOT NULL, effect_type TEXT, "
    "effect_value REAL NOT NULL DEFAULT 1, duration INTEGER)",
    "CREATE TABLE IF NOT EXISTS user_items ("
    "user_id INTEGER NOT NULL, item_id INTEGER NOT NULL, "
    "quantity INTEGER NOT NULL DEFAULT 1, expires_at INTEGER, "
    "PRIMARY KEY (user_id, item_id))",
)

JOBS: dict[str, dict[str, int | str]] = {
    "cashier": {"name": "Cashier", "pay": 500},
    "waiter": {"name": "Waiter", "pay": 650},
    "mechanic": {"name": "Mechanic", "pay": 800},
    "programmer": {"name": "Programmer", "pay": 1000},
    "doctor": {"name": "Doctor", "pay": 1300},
    "pilot": {"name": "Pilot", "pay": 1600},
    "ceo": {"name": "CEO", "pay": 2000},
}

SLOT_SYMBOLS: dict[str, dict[str, float | int]] = {
    "🍒": {"weight": 35, "payout": 1.5},
    "🍊": {"weight": 25, "payout": 2.0},
    "🍇": {"weight": 20, "payout": 2.5},
    "🍎": {"weight": 12, "payout": 3.0},
    "💎": {"weight": 6, "payout": 5.0},
    "🎰": {"weight": 2, "payout": 10.0},
}

RED_NUMBERS = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}

SHOP_ITEMS: list[dict] = [
    {
        "name": "Lucky Charm",
        "description": "Increases gambling win chances by 50% for 24 hours.",
        "price": 50_000,
        "effect_type": "gambling_luck",
        "effect_value": 1.5,
        "duration": 24,
    },
    {
        "name": "Money Magnet",
        "description": "Increases all earnings by 25% for 12 hours.",
        "price": 75_000,
        "effect_type": "earnings_boost",
        "effect_value": 1.25,
        "duration": 12,
    },
    {
        "name": "Golden Ticket",
        "description": "Doubles your next gambling win.",
        "price": 100_000,
        "effect_type": "next_gamble_multiplier",
        "effect_value": 2.0,
        "duration": None,
    },
    {
        "name": "Daily Doubler",
        "description": "Doubles your next daily reward.",
        "price": 25_000,
        "effect_type": "daily_boost",
        "effect_value": 2.0,
        "duration": None,
    },
    {
        "name": "Work Whistle",
        "description": "Halves your work cooldown for 12 hours.",
        "price": 40_000,
        "effect_type": "work_cooldown",
        "effect_value": 0.5,
        "duration": 12,
    },
]


def in_guild(function):
    return commands.guild_only()(function)


def timestamp() -> int:
    return int(time.time())


def duration(seconds: int | float) -> str:
    return format_timespan(timedelta(seconds=max(int(seconds), 0)))


def parse_amount(argument: str, maximum: int) -> int | None:
    argument = argument.strip().lower()
    if argument in {"all", "max"}:
        return maximum
    try:
        return int(argument.replace(",", "").replace("_", ""))
    except ValueError:
        return None


def effect_text(effect_type: str | None, value: float, hours: int | None = None) -> str:
    if effect_type == "gambling_luck":
        text = f"+{(value - 1) * 100:.0f}% win chance in chance-based games"
    elif effect_type == "earnings_boost":
        text = f"+{(value - 1) * 100:.0f}% coins from daily, work and beg"
    elif effect_type == "next_gamble_multiplier":
        text = f"x{value:g} payout on your next gambling win"
    elif effect_type == "daily_boost":
        text = f"x{value:g} your next daily reward"
    elif effect_type == "work_cooldown":
        text = f"-{(1 - value) * 100:.0f}% work cooldown"
    else:
        text = f"x{value:g} {effect_type or 'no effect'}"

    if hours:
        text += f" for {hours} hours"
    return text


async def ensure_schema(bot: commands.Bot) -> None:
    """Create the economy tables and default shop items once per bot."""

    if getattr(bot, "_economy_schema_ready", False):
        return

    statements = [
        statement.strip()
        for statement in SCHEMA_PATH.read_text().split(";")
        if statement.strip()
    ]
    for statement in statements:
        await bot.database.execute(statement)

    tables = {
        record["name"]
        for record in await bot.database.fetchall(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    if not set(REQUIRED_TABLES).issubset(tables):
        for statement in FALLBACK_SCHEMA:
            await bot.database.execute(statement)

    for item in SHOP_ITEMS:
        await bot.database.execute(
            """
            INSERT INTO shop_items
            (name, description, price, effect_type, effect_value, duration)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (name) DO NOTHING
            """,
            (
                item["name"],
                item["description"],
                item["price"],
                item["effect_type"],
                item["effect_value"],
                item["duration"],
            ),
        )

    bot._economy_schema_ready = True


# --------------------------------------------------------------------- blackjack

CARD_SUITS = ("♠️", "♥️", "♦️", "♣️")
CARD_RANKS = (
    "A",
    "2",
    "3",
    "4",
    "5",
    "6",
    "7",
    "8",
    "9",
    "10",
    "J",
    "Q",
    "K",
)


def new_deck() -> list[tuple[str, str]]:
    return [(rank, suit) for suit in CARD_SUITS for rank in CARD_RANKS]


def format_card(card: tuple[str, str]) -> str:
    rank, suit = card
    return f"{suit}{rank}"


def hand_value(hand: list[tuple[str, str]]) -> int:
    total = 0
    aces = 0

    for rank, _ in hand:
        if rank == "A":
            aces += 1
        elif rank in {"J", "Q", "K"}:
            total += 10
        else:
            total += int(rank)

    for _ in range(aces):
        total += 11 if total + 11 <= 21 else 1

    return total


class BlackjackGame:
    def __init__(self, user_id: int, bet: int, can_double: bool) -> None:
        self.user_id = user_id
        self.bet = bet
        self.can_double = can_double
        self.deck = new_deck()
        random.shuffle(self.deck)
        self.player = [self.draw(), self.draw()]
        self.dealer = [self.draw(), self.draw()]
        self.finished = False
        self.settled = False
        self.result: str | None = None
        self.multiplier = 0.0

    def draw(self) -> tuple[str, str]:
        if not self.deck:
            self.deck = new_deck()
            random.shuffle(self.deck)
        return self.deck.pop()

    def value(self, hand: list[tuple[str, str]]) -> int:
        return hand_value(hand)

    def check_natural(self) -> None:
        if self.value(self.player) == 21:
            if self.value(self.dealer) == 21:
                self.finish("push")
            else:
                self.finish("blackjack")

    def hit(self) -> None:
        self.can_double = False
        self.player.append(self.draw())
        value = self.value(self.player)

        if value > 21:
            self.finish("bust")
        elif value == 21:
            self.stand()

    def double(self) -> None:
        self.can_double = False
        self.bet *= 2
        self.player.append(self.draw())

        if self.value(self.player) > 21:
            self.finish("bust")
        else:
            self.stand()

    def stand(self) -> None:
        while self.value(self.dealer) < 17:
            self.dealer.append(self.draw())

        player = self.value(self.player)
        dealer = self.value(self.dealer)

        if dealer > 21 or player > dealer:
            self.finish("win")
        elif player == dealer:
            self.finish("push")
        else:
            self.finish("lose")

    def finish(self, result: str) -> None:
        self.finished = True
        self.result = result
        self.multiplier = {
            "win": 2.0,
            "blackjack": 2.5,
            "push": 1.0,
            "lose": 0.0,
            "bust": 0.0,
        }[result]


class BlackjackView(ui.DesignerView):
    def __init__(self, cog: Economy, game: BlackjackGame) -> None:
        self.cog = cog
        self.game = game

        block = container(self.text())
        if not game.finished:
            hit_button = ui.Button(label="Hit", style=rum.ButtonStyle.primary)
            stand_button = ui.Button(label="Stand", style=rum.ButtonStyle.secondary)
            double_button = ui.Button(
                label="Double",
                style=rum.ButtonStyle.success,
                disabled=not game.can_double,
            )

            hit_button.callback = self.hit
            stand_button.callback = self.stand
            double_button.callback = self.double

            block.add_row(hit_button, stand_button, double_button)

        super().__init__(
            block,
            timeout=None if game.finished else 300,
            store=True,
        )

    def text(self) -> str:
        game = self.game

        if game.finished:
            dealer = " ".join(format_card(card) for card in game.dealer)
            dealer_value: int | str = game.value(game.dealer)
        else:
            dealer = f"{format_card(game.dealer[0])} 🂠"
            dealer_value = "?"

        lines = [
            "## Blackjack",
            f"**Dealer**: {dealer} ({dealer_value})",
            f"**You**: {' '.join(format_card(card) for card in game.player)} "
            f"({game.value(game.player)})",
            f"**Bet**: `{game.bet:,}` coins",
            "{separator.small}",
        ]

        if game.finished:
            payout = int(game.bet * game.multiplier)
            if game.result == "blackjack":
                lines.append(f"🎉 **Blackjack!** You won `{payout:,}` coins.")
            elif game.result == "win":
                lines.append(f"🎉 You won `{payout:,}` coins!")
            elif game.result == "push":
                lines.append(f"🤝 Push - your `{game.bet:,}` coin bet was returned.")
            elif game.result == "bust":
                lines.append(f"💥 Bust - you lost `{game.bet:,}` coins.")
            else:
                lines.append(f"😢 The dealer wins - you lost `{game.bet:,}` coins.")
        else:
            lines.append("Use the buttons below to play.")

        return "\n".join(lines)

    async def hit(self, interaction: rum.Interaction) -> None:
        if interaction.user.id != self.game.user_id:
            return

        self.game.hit()
        await self.update(interaction)

    async def stand(self, interaction: rum.Interaction) -> None:
        if interaction.user.id != self.game.user_id:
            return

        self.game.stand()
        await self.update(interaction)

    async def double(self, interaction: rum.Interaction) -> None:
        if interaction.user.id != self.game.user_id or not self.game.can_double:
            return

        await self.cog.credit_wallet(self.game.user_id, -self.game.bet)
        await self.cog.log(self.game.user_id, "blackjack_double", -self.game.bet)
        self.game.double()
        await self.update(interaction)

    async def update(self, interaction: rum.Interaction) -> None:
        if self.game.finished and not self.game.settled:
            self.game.settled = True
            await self.cog.settle_blackjack(
                self.game.user_id,
                self.game.bet,
                self.game.multiplier,
                self.game.result or "lose",
            )

        await interaction.response.edit_message(
            view=BlackjackView(self.cog, self.game)
        )


# -------------------------------------------------------------------------- cog


class Economy(commands.Cog):
    """Interact and play games with other users to earn coins and gems."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_before_invoke(self, ctx: ElinaContext) -> None:
        await ensure_schema(self.bot)

    # ------------------------------------------------------------------ helpers

    async def account(self, user_id: int) -> dict:
        await self.bot.database.execute(
            """
            INSERT INTO economy (user_id, created_at) VALUES (?, ?)
            ON CONFLICT (user_id) DO NOTHING
            """,
            (user_id, timestamp()),
        )
        record = await self.bot.database.fetchone(
            "SELECT * FROM economy WHERE user_id = ?", (user_id,)
        )
        assert record is not None
        return record

    async def balance_of(self, user_id: int) -> tuple[int, int, int]:
        record = await self.account(user_id)
        return record["wallet"], record["bank"], record["gems"]

    async def credit_wallet(self, user_id: int, amount: int) -> None:
        await self.account(user_id)
        await self.bot.database.execute(
            "UPDATE economy SET wallet = MAX(0, wallet + ?) WHERE user_id = ?",
            (amount, user_id),
        )

    async def credit_bank(self, user_id: int, amount: int) -> None:
        await self.account(user_id)
        await self.bot.database.execute(
            "UPDATE economy SET bank = MAX(0, bank + ?) WHERE user_id = ?",
            (amount, user_id),
        )

    async def log(self, user_id: int, kind: str, amount: int) -> None:
        await self.bot.database.execute(
            """
            INSERT INTO economy_ledger (user_id, type, amount, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, kind, amount, timestamp()),
        )

    async def job(self, user_id: int) -> dict | None:
        return await self.bot.database.fetchone(
            "SELECT * FROM economy_job WHERE user_id = ?", (user_id,)
        )

    async def effects(self, user_id: int) -> dict[str, dict]:
        records = await self.bot.database.fetchall(
            """
            SELECT si.effect_type, si.effect_value, ui.expires_at
            FROM user_items AS ui
            JOIN shop_items AS si ON si.item_id = ui.item_id
            WHERE ui.user_id = ?
              AND ui.quantity > 0
              AND (ui.expires_at IS NULL OR ui.expires_at > ?)
            """,
            (user_id, timestamp()),
        )

        effects: dict[str, dict] = {}
        for record in records:
            if record["effect_type"]:
                effects[record["effect_type"]] = {
                    "value": float(record["effect_value"]),
                    "expires_at": record["expires_at"],
                }
        return effects

    async def boost(self, user_id: int, effect_type: str, default: float = 1.0) -> float:
        return float(
            (await self.effects(user_id)).get(effect_type, {}).get("value", default)
        )

    async def consume(self, user_id: int, effect_type: str) -> None:
        await self.bot.database.execute(
            """
            UPDATE user_items
            SET quantity = quantity - 1
            WHERE user_id = ? AND quantity > 0 AND item_id IN (
                SELECT item_id FROM shop_items WHERE effect_type = ?
            )
            """,
            (user_id, effect_type),
        )

    async def chance(self, user_id: int, base: float, streak: int = 0) -> float:
        value = base * await self.boost(user_id, "gambling_luck")
        if streak > 3:
            value *= 0.8
        return min(value, 0.75)

    async def prepare_bet(
        self, ctx: ElinaContext, amount: str
    ) -> tuple[dict | None, int | None]:
        account = await self.account(ctx.author.id)
        bet = parse_amount(amount, account["wallet"])

        if bet is None:
            await ctx.warn("Please provide a valid amount or `all`.")
            return None, None

        if bet < MIN_BET:
            await ctx.warn(f"The minimum bet is **{MIN_BET:,}** coins.")
            return None, None

        if bet > account["wallet"]:
            await ctx.warn("You don't have enough coins in your wallet.")
            return None, None

        now = timestamp()
        gambled = account["daily_gambled"]
        if account["daily_gambled_at"] // 86400 != now // 86400:
            gambled = 0
            await self.bot.database.execute(
                """
                UPDATE economy SET daily_gambled = 0, daily_gambled_at = ?
                WHERE user_id = ?
                """,
                (now, ctx.author.id),
            )

        if gambled + bet > DAILY_GAMBLE_LIMIT:
            await ctx.warn(
                f"You've reached the daily gambling limit of "
                f"**{DAILY_GAMBLE_LIMIT:,}** coins. You can gamble "
                f"**{DAILY_GAMBLE_LIMIT - gambled:,}** more today."
            )
            return None, None

        return account, bet

    async def settle_gamble(
        self, ctx: ElinaContext, bet: int, won: bool, payout: float
    ) -> int:
        winnings = 0

        if won:
            multiplier = await self.boost(ctx.author.id, "next_gamble_multiplier")
            winnings = int(bet * payout * multiplier)
            await self.credit_wallet(ctx.author.id, winnings - bet)
            await self.bot.database.execute(
                "UPDATE economy SET win_streak = win_streak + 1 WHERE user_id = ?",
                (ctx.author.id,),
            )
            if multiplier > 1:
                await self.consume(ctx.author.id, "next_gamble_multiplier")
            await self.log(ctx.author.id, "gamble_win", winnings - bet)
        else:
            await self.credit_wallet(ctx.author.id, -bet)
            await self.bot.database.execute(
                "UPDATE economy SET win_streak = 0 WHERE user_id = ?",
                (ctx.author.id,),
            )
            await self.log(ctx.author.id, "gamble_loss", -bet)

        await self.bot.database.execute(
            """
            UPDATE economy SET daily_gambled = daily_gambled + ?, daily_gambled_at = ?
            WHERE user_id = ?
            """,
            (bet, timestamp(), ctx.author.id),
        )
        return winnings

    async def settle_blackjack(
        self, user_id: int, bet: int, multiplier: float, result: str
    ) -> None:
        payout = int(bet * multiplier)
        if payout:
            await self.credit_wallet(user_id, payout)
        await self.log(user_id, f"blackjack_{result}", payout - bet)
        await self.bot.database.execute(
            """
            UPDATE economy SET daily_gambled = daily_gambled + ?, daily_gambled_at = ?
            WHERE user_id = ?
            """,
            (bet, timestamp(), user_id),
        )

    # ----------------------------------------------------------------- accounts

    @commands.command(name="start", aliases=["register"])
    async def start(self, ctx: ElinaContext) -> None:
        """Start your economy journey with some starter coins."""

        account = await self.account(ctx.author.id)
        if account["started"]:
            await ctx.warn("You already have an economy account!")
            return

        await self.bot.database.execute(
            """
            UPDATE economy
            SET wallet = wallet + ?, bank_capacity = MAX(bank_capacity, ?), started = 1
            WHERE user_id = ?
            """,
            (STARTING_WALLET, STARTING_BANK_CAPACITY, ctx.author.id),
        )
        await self.log(ctx.author.id, "account_created", STARTING_WALLET)

        await ctx.show(
            card(
                f"## Welcome to the Economy!\n"
                f"Your account was created with:\n"
                f"💶 `{STARTING_WALLET:,}` coins in your wallet\n"
                f"🏦 `{STARTING_BANK_CAPACITY:,}` bank capacity\n"
                f"{{separator.small}}\n"
                f"**Quick start**\n"
                f"Use `{ctx.clean_prefix}daily` for daily rewards\n"
                f"Use `{ctx.clean_prefix}work` to earn more coins\n"
                f"Use `{ctx.clean_prefix}bank deposit` to protect your coins"
            )
        )

    @commands.command(name="balance", aliases=["bal"])
    async def balance(
        self, ctx: ElinaContext, user: MemberOrUser = None
    ) -> None:
        """Check your or another user's balance."""

        target = user or ctx.author
        wallet, bank, gems = await self.balance_of(target.id)

        await ctx.show(
            card(
                f"## {target.display_name}'s Balance\n"
                f"💶 **Wallet**: `{wallet:,}`\n"
                f"🏦 **Bank**: `{bank:,}`\n"
                f"💎 **Gems**: `{gems:,}`"
            )
        )

    # --------------------------------------------------------------------- bank

    @commands.group(name="bank", invoke_without_command=True)
    async def bank(self, ctx: ElinaContext) -> None:
        """Bank management commands."""

        account = await self.account(ctx.author.id)
        now = timestamp()

        if (
            account["last_interest"]
            and now - account["last_interest"] < INTEREST_COOLDOWN
        ):
            remaining = INTEREST_COOLDOWN - (now - account["last_interest"])
            status = f"Available in {duration(remaining)}"
        else:
            status = "Available now!"

        await ctx.show(
            card(
                f"## {ctx.author.display_name}'s Bank Account\n"
                f"🏦 **Balance**: `{account['bank']:,}/{account['bank_capacity']:,}`\n"
                f"💶 **Wallet**: `{account['wallet']:,}`\n"
                f"📈 **Interest**: {status}"
            )
        )

    @bank.command(name="deposit")
    async def bank_deposit(self, ctx: ElinaContext, amount: str) -> None:
        """Deposit coins into your bank account."""

        account = await self.account(ctx.author.id)
        value = parse_amount(amount, account["wallet"])

        if value is None:
            await ctx.warn("Please provide a valid number or `all`.")
            return
        if value <= 0:
            await ctx.warn("The amount must be positive.")
            return
        if value > account["wallet"]:
            await ctx.warn("You don't have enough coins in your wallet.")
            return

        space = account["bank_capacity"] - account["bank"]
        if value > space:
            await ctx.warn(f"Your bank only has space for `{space:,}` more coins.")
            return

        await self.credit_wallet(ctx.author.id, -value)
        await self.credit_bank(ctx.author.id, value)
        await self.log(ctx.author.id, "deposit", value)
        await ctx.approve(f"Deposited `{value:,}` coins into your bank account.")

    @bank.command(name="withdraw")
    async def bank_withdraw(self, ctx: ElinaContext, amount: str) -> None:
        """Withdraw coins from your bank account."""

        account = await self.account(ctx.author.id)
        value = parse_amount(amount, account["bank"])

        if value is None:
            await ctx.warn("Please provide a valid number or `all`.")
            return
        if value <= 0:
            await ctx.warn("The amount must be positive.")
            return
        if value > account["bank"]:
            await ctx.warn("You don't have enough coins in your bank.")
            return

        await self.credit_bank(ctx.author.id, -value)
        await self.credit_wallet(ctx.author.id, value)
        await self.log(ctx.author.id, "withdraw", value)
        await ctx.approve(f"Withdrew `{value:,}` coins from your bank account.")

    @bank.command(name="upgrade")
    async def bank_upgrade(self, ctx: ElinaContext) -> None:
        """Upgrade your bank account capacity."""

        account = await self.account(ctx.author.id)
        cost = int(account["bank_capacity"] * 0.2)
        gem_cost = max(1, cost // 10_000)
        new_capacity = int(account["bank_capacity"] * 1.5)

        if account["wallet"] < cost:
            await ctx.warn(f"You need `{cost:,}` coins to upgrade your bank capacity.")
            return
        if account["gems"] < gem_cost:
            await ctx.warn(f"You need `{gem_cost:,}` gems to upgrade your bank capacity.")
            return

        if not await ctx.yes_no(
            f"Upgrade your bank capacity to `{new_capacity:,}` coins?\n"
            f"This costs `{cost:,}` coins and `{gem_cost:,}` gems."
        ):
            return

        await self.bot.database.execute(
            """
            UPDATE economy
            SET wallet = wallet - ?, gems = gems - ?, bank_capacity = ?
            WHERE user_id = ?
            """,
            (cost, gem_cost, new_capacity, ctx.author.id),
        )
        await ctx.approve(f"Upgraded your bank capacity to `{new_capacity:,}` coins!")

    @bank.command(name="interest", aliases=["claim"])
    async def bank_interest(self, ctx: ElinaContext) -> None:
        """Claim your daily bank interest."""

        account = await self.account(ctx.author.id)
        now = timestamp()

        if account["last_interest"]:
            elapsed = now - account["last_interest"]
            if elapsed < INTEREST_COOLDOWN:
                await ctx.warn(
                    f"You can claim interest again in "
                    f"**{duration(INTEREST_COOLDOWN - elapsed)}**."
                )
                return

        if account["bank"] <= 0:
            await ctx.warn("You need coins in your bank to earn interest!")
            return

        interest = max(1, int(account["bank"] * INTEREST_RATE))
        await self.bot.database.execute(
            """
            UPDATE economy SET bank = bank + ?, last_interest = ?
            WHERE user_id = ?
            """,
            (interest, now, ctx.author.id),
        )
        await self.log(ctx.author.id, "interest", interest)
        await ctx.approve(f"You earned `{interest:,}` coins in interest!")

    # ----------------------------------------------------------------- transfer

    @commands.command(name="transfer", aliases=["pay", "give"])
    async def transfer(
        self, ctx: ElinaContext, user: MemberOrUser, amount: str
    ) -> None:
        """Transfer coins to another user."""

        if user.bot:
            await ctx.warn("You can't transfer coins to bots!")
            return
        if user.id == ctx.author.id:
            await ctx.warn("You can't transfer coins to yourself!")
            return

        account = await self.account(ctx.author.id)
        value = parse_amount(amount, account["wallet"])

        if value is None:
            await ctx.warn("Please provide a valid number.")
            return
        if value <= 0:
            await ctx.warn("The amount must be positive.")
            return
        if value > account["wallet"]:
            await ctx.warn("You don't have enough coins in your wallet.")
            return

        if not await ctx.yes_no(
            f"Are you sure you want to transfer `{value:,}` coins to **{user.name}**?"
        ):
            return

        await self.credit_wallet(ctx.author.id, -value)
        await self.credit_wallet(user.id, value)
        await self.log(ctx.author.id, "transfer_sent", -value)
        await self.log(user.id, "transfer_received", value)
        await ctx.approve(f"Transferred `{value:,}` coins to **{user.name}**.")

    # ------------------------------------------------------------ daily / work

    @commands.command(name="daily")
    async def daily(self, ctx: ElinaContext) -> None:
        """Claim your daily reward."""

        account = await self.account(ctx.author.id)
        now = timestamp()
        streak = account["daily_streak"]

        if account["last_daily"]:
            elapsed = now - account["last_daily"]
            if elapsed < 86400:
                await ctx.warn(
                    f"You can claim your daily reward again in "
                    f"**{duration(86400 - elapsed)}**."
                )
                return
            if elapsed >= 172800:
                streak = 0

        reward = DAILY_REWARD + min(streak * DAILY_STREAK_BONUS, DAILY_MAX_BONUS)
        reward = int(reward * await self.boost(ctx.author.id, "earnings_boost"))

        if await self.boost(ctx.author.id, "daily_boost") > 1:
            reward *= 2
            await self.consume(ctx.author.id, "daily_boost")
            doubled = "\n-# Daily Doubler applied!"
        else:
            doubled = ""

        new_streak = streak + 1
        gems = new_streak // 7 if new_streak % 7 == 0 else 0

        await self.bot.database.execute(
            """
            UPDATE economy
            SET wallet = wallet + ?, gems = gems + ?, last_daily = ?, daily_streak = ?
            WHERE user_id = ?
            """,
            (reward, gems, now, new_streak, ctx.author.id),
        )
        await self.log(ctx.author.id, "daily", reward)

        milestone = 7 - (new_streak % 7)
        await ctx.show(
            card(
                f"## Daily Reward Claimed!\n"
                f"💶 **Reward**: `{reward:,}` coins{doubled}\n"
                f"🔥 **Streak**: `{new_streak}` days\n"
                f"💎 **Gems**: `{gems:,}`\n"
                f"{{separator.small}}\n"
                f"-# {milestone} more day{'s' if milestone != 1 else ''} "
                f"until the next gem reward."
            )
        )

    @commands.command(name="work")
    async def work(self, ctx: ElinaContext) -> None:
        """Work at your job to earn money."""

        await self.account(ctx.author.id)
        job = await self.job(ctx.author.id)

        if job is None or not job["current_job"]:
            await ctx.warn(
                f"You don't have a job! Use `{ctx.clean_prefix}jobs` "
                "to see available positions."
            )
            return

        now = timestamp()
        cooldown = int(WORK_COOLDOWN * await self.boost(ctx.author.id, "work_cooldown"))

        if job["last_work"] and now - job["last_work"] < cooldown:
            remaining = cooldown - (now - job["last_work"])
            await ctx.warn(f"You can work again in **{duration(remaining)}**.")
            return

        data = JOBS.get(job["current_job"], {"name": "Worker", "pay": 500})
        pay = int(
            (int(data["pay"]) + (job["job_level"] - 1) * 50)
            * await self.boost(ctx.author.id, "earnings_boost")
        )

        experience = job["job_experience"] + 1
        level = job["job_level"]
        promoted = experience >= level * 10
        if promoted:
            level += 1
            experience = 0

        await self.bot.database.execute(
            """
            UPDATE economy_job
            SET job_experience = ?, job_level = ?, last_work = ?
            WHERE user_id = ?
            """,
            (experience, level, now, ctx.author.id),
        )
        await self.credit_wallet(ctx.author.id, pay)
        await self.log(ctx.author.id, "work", pay)

        message = f"You earned `{pay:,}` coins working as a **{data['name']}**."
        if promoted:
            message += f"\n🎉 You were promoted to level **{level}**!"
        await ctx.approve(message)

    @commands.group(name="jobs", invoke_without_command=True)
    async def jobs(self, ctx: ElinaContext) -> None:
        """View the available job listings."""

        lines = [
            f"**{data['name']}** - `{int(data['pay']):,}` coins/hour"
            for data in JOBS.values()
        ]
        await ctx.show(
            card(
                f"## Available Jobs\n"
                + "\n".join(lines)
                + f"\n{{separator.small}}\n"
                f"Use `{ctx.clean_prefix}jobs apply <job>` to get hired."
            )
        )

    @jobs.command(name="apply")
    async def jobs_apply(self, ctx: ElinaContext, *, job_name: str) -> None:
        """Apply for a job from the listings."""

        key = job_name.strip().lower()
        if key not in JOBS:
            await ctx.warn(
                f"That job doesn't exist. Choose one of: "
                f"{', '.join(f'`{name}`' for name in JOBS)}."
            )
            return

        existing = await self.job(ctx.author.id)
        if existing and existing["current_job"]:
            await ctx.warn(
                f"You already have a job! Use `{ctx.clean_prefix}quit` first."
            )
            return

        await self.bot.database.execute(
            """
            INSERT INTO economy_job (user_id, current_job) VALUES (?, ?)
            ON CONFLICT (user_id) DO UPDATE SET current_job = excluded.current_job
            """,
            (ctx.author.id, key),
        )
        await ctx.approve(f"You were hired as a **{JOBS[key]['name']}**!")

    @commands.command(name="quit", aliases=["resign"])
    async def quit(self, ctx: ElinaContext) -> None:
        """Quit your current job."""

        job = await self.job(ctx.author.id)
        if job is None or not job["current_job"]:
            await ctx.warn("You don't have a job to quit.")
            return

        name = JOBS.get(job["current_job"], {"name": "Worker"})["name"]
        if not await ctx.yes_no(f"Are you sure you want to quit as a **{name}**?"):
            return

        await self.bot.database.execute(
            "DELETE FROM economy_job WHERE user_id = ?", (ctx.author.id,)
        )
        await ctx.approve("You quit your job.")

    # --------------------------------------------------------------- beg / rob

    @commands.command(name="beg", aliases=["panhandle"])
    @commands.cooldown(1, BEG_COOLDOWN, commands.BucketType.user)
    async def beg(self, ctx: ElinaContext) -> None:
        """Beg for a few coins."""

        await self.account(ctx.author.id)
        amount = int(
            random.randint(25, 250) * await self.boost(ctx.author.id, "earnings_boost")
        )
        await self.credit_wallet(ctx.author.id, amount)
        await self.log(ctx.author.id, "beg", amount)
        await ctx.approve(
            f"A kind stranger gave you `{amount:,}` coins. Maybe try again later?"
        )

    @commands.command(name="rob", aliases=["steal"])
    @commands.cooldown(1, ROB_COOLDOWN, commands.BucketType.user)
    @in_guild
    async def rob(self, ctx: ElinaContext, member: rum.Member) -> None:
        """Attempt to steal coins from another member's wallet."""

        if member.bot:
            await ctx.warn("You can't rob bots!")
            return
        if member.id == ctx.author.id:
            await ctx.warn("You can't rob yourself!")
            return

        robber = await self.account(ctx.author.id)
        victim = await self.account(member.id)

        if victim["wallet"] < MIN_BET:
            await ctx.warn(f"**{member.name}** doesn't have enough coins to rob.")
            return

        if random.random() < ROB_SUCCESS:
            stolen = max(1, int(victim["wallet"] * random.uniform(0.1, 0.3)))
            await self.credit_wallet(member.id, -stolen)
            await self.credit_wallet(ctx.author.id, stolen)
            await self.log(member.id, "robbed", -stolen)
            await self.log(ctx.author.id, "rob", stolen)
            await ctx.approve(
                f"You robbed `{stolen:,}` coins from **{member.name}** and got away!"
            )
            return

        fine = min(robber["wallet"], max(100, int(robber["wallet"] * 0.1)))
        await self.credit_wallet(ctx.author.id, -fine)
        await self.log(ctx.author.id, "rob_failed", -fine)
        await ctx.warn(
            f"You got caught trying to rob **{member.name}** and paid a "
            f"`{fine:,}` coin fine."
        )

    # -------------------------------------------------------------- leaderboard

    @commands.command(name="leaderboard", aliases=["lb", "richest", "top"])
    async def leaderboard(self, ctx: ElinaContext) -> None:
        """View the richest users."""

        records = await self.bot.database.fetchall(
            """
            SELECT user_id, wallet, bank FROM economy
            ORDER BY (wallet + bank) DESC
            LIMIT 10
            """
        )
        if not records:
            await ctx.warn("Nobody has an economy account yet.")
            return

        entries = []
        for position, record in enumerate(records, 1):
            user = self.bot.get_user(record["user_id"])
            name = str(user) if user else f"<@{record['user_id']}>"
            entries.append(
                f"**{position}.** {name} - **{record['wallet'] + record['bank']:,}** coins\n"
                f"-# Wallet: {record['wallet']:,} | Bank: {record['bank']:,}"
            )

        await ctx.show(card("## Richest Users\n" + "\n".join(entries)))

    # --------------------------------------------------------------------- shop

    @commands.group(name="shop", invoke_without_command=True)
    async def shop(self, ctx: ElinaContext) -> None:
        """View the items available in the shop."""

        items = await self.bot.database.fetchall(
            "SELECT * FROM shop_items ORDER BY price"
        )
        if not items:
            await ctx.warn("The shop is empty.")
            return

        entries = [
            f"**{item['name']}** - `{item['price']:,}` coins\n"
            f"-# {item['description']}"
            for item in items
        ]
        await ctx.show(
            card(
                f"## Item Shop\n"
                f"Use `{ctx.clean_prefix}shop buy <item>` to purchase.\n"
                f"{{separator.small}}\n" + "\n".join(entries)
            )
        )

    @shop.command(name="buy")
    async def shop_buy(self, ctx: ElinaContext, *, item_name: str) -> None:
        """Purchase an item from the shop."""

        item = await self.bot.database.fetchone(
            "SELECT * FROM shop_items WHERE name = ? COLLATE NOCASE", (item_name,)
        )
        if item is None:
            await ctx.warn(f"No item named **{item_name}** exists.")
            return

        account = await self.account(ctx.author.id)
        if account["wallet"] < item["price"]:
            await ctx.warn(f"You need `{item['price']:,}` coins to buy this item.")
            return

        if not await ctx.yes_no(
            f"Buy **{item['name']}** for `{item['price']:,}` coins?"
        ):
            return

        expires_at = (
            timestamp() + item["duration"] * 3600 if item["duration"] else None
        )
        await self.bot.database.execute(
            """
            INSERT INTO user_items (user_id, item_id, expires_at) VALUES (?, ?, ?)
            ON CONFLICT (user_id, item_id) DO UPDATE SET
                quantity = user_items.quantity + 1,
                expires_at = excluded.expires_at
            """,
            (ctx.author.id, item["item_id"], expires_at),
        )
        await self.credit_wallet(ctx.author.id, -item["price"])
        await self.log(ctx.author.id, "shop_purchase", -item["price"])
        await ctx.approve(f"You purchased **{item['name']}**!")

    @shop.command(name="preview", aliases=["effects"])
    async def shop_preview(
        self, ctx: ElinaContext, *, item_name: str = None
    ) -> None:
        """Preview an item's effect or view your active effects."""

        if item_name:
            item = await self.bot.database.fetchone(
                "SELECT * FROM shop_items WHERE name = ? COLLATE NOCASE",
                (item_name,),
            )
            if item is None:
                await ctx.warn(f"No item named **{item_name}** exists.")
                return

            await ctx.show(
                card(
                    f"## {item['name']}\n"
                    f"{item['description']}\n"
                    f"{{separator.small}}\n"
                    f"**Effect**: {effect_text(item['effect_type'], item['effect_value'], item['duration'])}\n"
                    f"**Price**: `{item['price']:,}` coins"
                )
            )
            return

        effects = await self.effects(ctx.author.id)
        if not effects:
            await ctx.warn("You have no active effects.")
            return

        now = timestamp()
        entries = []
        for effect_type, data in effects.items():
            if data["expires_at"]:
                status = f"Expires in {duration(data['expires_at'] - now)}"
            else:
                status = "One-time use"
            entries.append(
                f"**{effect_type.replace('_', ' ').title()}**\n"
                f"-# {effect_text(effect_type, data['value'])} | {status}"
            )

        await ctx.show(card("## Your Active Effects\n" + "\n".join(entries)))

    @shop.command(name="inventory", aliases=["inv"])
    async def shop_inventory(self, ctx: ElinaContext) -> None:
        """View the items you have purchased."""

        records = await self.bot.database.fetchall(
            """
            SELECT ui.quantity, ui.expires_at, si.name, si.description,
                   si.effect_type, si.effect_value, si.duration
            FROM user_items AS ui
            JOIN shop_items AS si ON si.item_id = ui.item_id
            WHERE ui.user_id = ? AND ui.quantity > 0
            ORDER BY si.name
            """,
            (ctx.author.id,),
        )
        if not records:
            await ctx.warn("You don't have any items.")
            return

        now = timestamp()
        entries = []
        for record in records:
            if record["expires_at"] is None:
                status = "One-time use"
            elif record["expires_at"] <= now:
                status = "Expired"
            else:
                status = f"Active - {duration(record['expires_at'] - now)} remaining"

            entries.append(
                f"**{record['name']}** (x{record['quantity']})\n"
                f"-# {record['description']}\n"
                f"-# {effect_text(record['effect_type'], record['effect_value'], record['duration'])} | {status}"
            )

        await ctx.show(card("## Your Inventory\n" + "\n".join(entries)))

    # ------------------------------------------------------------------ gambling

    @commands.group(name="gamble", invoke_without_command=True)
    async def gamble(self, ctx: ElinaContext) -> None:
        """Play games of chance to win coins."""

        await ctx.show(
            card(
                f"## Game Center\n"
                f"**🪙 Coinflip**: `{ctx.clean_prefix}gamble coinflip <heads/tails> <amount>`\n"
                f"**🎲 Dice**: `{ctx.clean_prefix}gamble dice normal|match|higher <amount>`\n"
                f"**🎰 Slots**: `{ctx.clean_prefix}gamble slots <amount>`\n"
                f"**🃏 Blackjack**: `{ctx.clean_prefix}gamble blackjack <amount>`\n"
                f"**🎡 Roulette**: `{ctx.clean_prefix}gamble roulette <bet> <amount>`\n"
                f"{{separator.small}}\n"
                f"The minimum bet is `{MIN_BET:,}` coins and the daily limit is "
                f"`{DAILY_GAMBLE_LIMIT:,}` coins."
            )
        )

    @gamble.command(name="coinflip", aliases=["cf"])
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def coinflip(self, ctx: ElinaContext, choice: str, amount: str) -> None:
        """Flip a coin and double your money! (heads or tails)."""

        choice = choice.lower()
        if choice not in {"h", "t", "heads", "tails"}:
            await ctx.warn("Please choose `heads` or `tails` (or `h`/`t`).")
            return
        choice = "heads" if choice in {"h", "heads"} else "tails"

        account, bet = await self.prepare_bet(ctx, amount)
        if account is None or bet is None:
            return

        chance = await self.chance(ctx.author.id, 0.5, account["win_streak"])
        won = random.random() < chance
        result = choice if won else ("tails" if choice == "heads" else "heads")
        winnings = await self.settle_gamble(ctx, bet, won, 2.0)

        await ctx.show(
            card(
                f"## 🪙 Coinflip\n"
                f"**Bet**: `{bet:,}` coins on **{choice}**\n"
                f"**Result**: **{result}**\n"
                f"{{separator.small}}\n"
                + (
                    f"🎉 You won `{winnings:,}` coins!"
                    if won
                    else f"😢 You lost `{bet:,}` coins."
                )
            )
        )

    @gamble.group(name="dice", invoke_without_command=True)
    async def dice(self, ctx: ElinaContext) -> None:
        """View the available dice games."""

        await ctx.show(
            card(
                f"## 🎲 Dice Games\n"
                f"`{ctx.clean_prefix}gamble dice normal <amount>` - win on a roll of 4 or higher\n"
                f"`{ctx.clean_prefix}gamble dice match <number> <amount>` - 5x payout on an exact match\n"
                f"`{ctx.clean_prefix}gamble dice higher <amount>` - bet if the next roll is higher"
            )
        )

    @dice.command(name="normal")
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def dice_normal(self, ctx: ElinaContext, amount: str) -> None:
        """Roll the dice and win on 4 or higher."""

        account, bet = await self.prepare_bet(ctx, amount)
        if account is None or bet is None:
            return

        chance = await self.chance(ctx.author.id, 0.5, account["win_streak"])
        won = random.random() < chance
        roll = random.randint(4, 6) if won else random.randint(1, 3)
        winnings = await self.settle_gamble(ctx, bet, won, 2.0)

        await ctx.show(
            card(
                f"## 🎲 Dice Roll\n"
                f"**Bet**: `{bet:,}` coins\n"
                f"**Roll**: **{roll}**\n"
                f"{{separator.small}}\n"
                + (
                    f"🎉 You won `{winnings:,}` coins!"
                    if won
                    else f"😢 You lost `{bet:,}` coins."
                )
            )
        )

    @dice.command(name="match")
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def dice_match(
        self, ctx: ElinaContext, number: int, amount: str
    ) -> None:
        """Match the exact number for a 5x payout."""

        if not 1 <= number <= 6:
            await ctx.warn("Please choose a number between **1** and **6**.")
            return

        account, bet = await self.prepare_bet(ctx, amount)
        if account is None or bet is None:
            return

        chance = await self.chance(ctx.author.id, 1 / 6, account["win_streak"])
        won = random.random() < chance
        roll = number if won else random.choice([n for n in range(1, 7) if n != number])
        winnings = await self.settle_gamble(ctx, bet, won, 5.0)

        await ctx.show(
            card(
                f"## 🎲 Dice Match\n"
                f"**Bet**: `{bet:,}` coins on **{number}**\n"
                f"**Roll**: **{roll}**\n"
                f"{{separator.small}}\n"
                + (
                    f"🎉 You won `{winnings:,}` coins!"
                    if won
                    else f"😢 You lost `{bet:,}` coins."
                )
            )
        )

    @dice.command(name="higher")
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def dice_higher(self, ctx: ElinaContext, amount: str) -> None:
        """Bet if the next roll will be higher."""

        account, bet = await self.prepare_bet(ctx, amount)
        if account is None or bet is None:
            return

        first = random.randint(1, 6)
        guess_higher = await ctx.yes_no(
            f"The first roll is **{first}**. Will the next roll be **higher**?"
        )

        chance = await self.chance(ctx.author.id, 0.5, account["win_streak"])
        won = random.random() < chance

        options = [
            number
            for number in range(1, 7)
            if (number > first if guess_higher else number < first)
        ]
        if not options:
            won = False
            second = random.randint(1, 6)
        elif won:
            second = random.choice(options)
        else:
            second = random.choice([n for n in range(1, 7) if n not in options])

        winnings = await self.settle_gamble(ctx, bet, won, 2.0)

        await ctx.show(
            card(
                f"## 🎲 Higher or Lower\n"
                f"**First roll**: **{first}**\n"
                f"**Your bet**: {'higher' if guess_higher else 'lower'} with `{bet:,}` coins\n"
                f"**Second roll**: **{second}**\n"
                f"{{separator.small}}\n"
                + (
                    f"🎉 You won `{winnings:,}` coins!"
                    if won
                    else f"😢 You lost `{bet:,}` coins."
                )
            )
        )

    @gamble.command(name="slots")
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def slots(self, ctx: ElinaContext, amount: str) -> None:
        """Play the slot machine."""

        account, bet = await self.prepare_bet(ctx, amount)
        if account is None or bet is None:
            return

        chance = await self.chance(ctx.author.id, 0.15, account["win_streak"])
        won = random.random() < chance

        symbols = list(SLOT_SYMBOLS)
        weights = [SLOT_SYMBOLS[symbol]["weight"] for symbol in symbols]

        if won:
            symbol = random.choices(symbols, weights=weights)[0]
            reels = [symbol] * 3
            payout = float(SLOT_SYMBOLS[symbol]["payout"])
        else:
            while True:
                reels = [random.choices(symbols, weights=weights)[0] for _ in range(3)]
                if not (reels[0] == reels[1] == reels[2]):
                    break
            payout = 0.0

        winnings = await self.settle_gamble(ctx, bet, won, payout)

        await ctx.show(
            card(
                f"## 🎰 Slot Machine\n"
                f"# [ {' | '.join(reels)} ]\n"
                f"**Bet**: `{bet:,}` coins\n"
                f"{{separator.small}}\n"
                + (
                    f"🎉 You won `{winnings:,}` coins! ({payout:g}x payout)"
                    if won
                    else f"😢 You lost `{bet:,}` coins."
                )
            )
        )

    @gamble.command(name="roulette")
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def roulette(self, ctx: ElinaContext, bet_type: str, amount: str) -> None:
        """Play roulette with red/black, even/odd, 1st/2nd/3rd or a number (0-36)."""

        bet_type = bet_type.lower()
        number: int | None = None

        if bet_type in {"red", "black", "even", "odd"}:
            multiplier = 2
        elif bet_type in {"1st", "2nd", "3rd"}:
            multiplier = 3
        else:
            try:
                number = int(bet_type)
            except ValueError:
                await ctx.warn(
                    "Invalid bet type! Choose `red`/`black`, `even`/`odd`, "
                    "`1st`/`2nd`/`3rd` or a number from **0** to **36**."
                )
                return
            if not 0 <= number <= 36:
                await ctx.warn("Please choose a number between **0** and **36**.")
                return
            multiplier = 35

        _account, bet = await self.prepare_bet(ctx, amount)
        if _account is None or bet is None:
            return

        spin = random.randint(0, 36)
        colour = "green" if spin == 0 else ("red" if spin in RED_NUMBERS else "black")

        if number is not None:
            won = spin == number
        elif bet_type in {"red", "black"}:
            won = colour == bet_type
        elif bet_type in {"even", "odd"}:
            won = spin != 0 and (spin % 2 == 0) == (bet_type == "even")
        else:
            index = {"1st": 1, "2nd": 2, "3rd": 3}[bet_type]
            won = spin != 0 and (spin - 1) // 12 + 1 == index

        winnings = await self.settle_gamble(ctx, bet, won, multiplier)

        await ctx.show(
            card(
                f"## 🎡 Roulette\n"
                f"**Bet**: `{bet:,}` coins on **{bet_type}**\n"
                f"**Result**: **{spin}** {colour}\n"
                f"{{separator.small}}\n"
                + (
                    f"🎉 You won `{winnings:,}` coins! ({multiplier}x payout)"
                    if won
                    else f"😢 You lost `{bet:,}` coins."
                )
            )
        )

    @gamble.command(name="blackjack", aliases=["bj"])
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def blackjack(self, ctx: ElinaContext, amount: str) -> None:
        """Play a game of blackjack against the dealer."""

        account, bet = await self.prepare_bet(ctx, amount)
        if account is None or bet is None:
            return

        can_double = account["wallet"] - bet >= bet
        await self.credit_wallet(ctx.author.id, -bet)
        await self.log(ctx.author.id, "blackjack_bet", -bet)

        game = BlackjackGame(ctx.author.id, bet, can_double)
        game.check_natural()

        if game.finished:
            game.settled = True
            await self.settle_blackjack(
                ctx.author.id, game.bet, game.multiplier, game.result or "lose"
            )
            await ctx.show(card(BlackjackView(self, game).text()))
            return

        await ctx.reply(
            view=BlackjackView(self, game),
            mention_author=False,
            allowed_mentions=rum.AllowedMentions.none(),
        )


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Economy(bot))
