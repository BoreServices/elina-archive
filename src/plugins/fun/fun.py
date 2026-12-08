from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import operator
import random
import re
import string
import unicodedata
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path

import rum
from rum import ui
from rum.ext import commands

from src.core.context import ElinaContext
from src.core.converters import MemberOrUser, TouchableMember
from src.core.ui.embed import card, container

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

MAGIC_8BALL = [
    "It is certain.",
    "Without a doubt.",
    "Yes definitely.",
    "You may rely on it.",
    "As I see it, yes.",
    "Most likely.",
    "Outlook good.",
    "Signs point to yes.",
    "Reply hazy, try again.",
    "Ask again later.",
    "Better not tell you now.",
    "Cannot predict now.",
    "Don't count on it.",
    "My reply is no.",
    "My sources say no.",
    "Outlook not so good.",
    "Very doubtful.",
]

VAPE_FLAVORS = [
    "Strawberry",
    "Mango",
    "Blue Raspberry",
    "Pineapple",
    "Grape",
    "Watermelon",
    "Lime",
    "Melon",
    "Apple",
    "Blueberry",
    "Tropical",
]


def in_guild(function):
    return commands.guild_only()(function)


async def ensure_schema(bot: commands.Bot) -> None:
    if getattr(bot, "_fun_schema_ready", False):
        return

    statements = [
        statement.strip()
        for statement in SCHEMA_PATH.read_text().split(";")
        if statement.strip()
    ]
    for statement in statements:
        await bot.database.execute(statement)

    bot._fun_schema_ready = True


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower().strip())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def flag_emoji(code: str) -> str:
    return "".join(chr(0x1F1E6 + ord(letter) - ord("a")) for letter in code.lower())


def format_date(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d")


def score(seed: str) -> int:
    digest = hashlib.sha256(seed.encode()).hexdigest()
    return int(digest, 16) % 101


def progress_bar(percent: int) -> str:
    filled = round(percent / 10)
    return "█" * filled + "░" * (10 - filled)


def uwuify(text: str) -> str:
    text = re.sub(r"[rl]", "w", text)
    text = re.sub(r"[RL]", "W", text)
    text = re.sub(r"n([aeiou])", r"ny\1", text)
    text = re.sub(r"N([aeiou])", r"Ny\1", text)
    text = text.replace("ove", "uv").replace("OVE", "UV")
    text = text.replace("th", "f").replace("TH", "F")
    text = re.sub(r"([!?.])", lambda match: match.group(1) * random.randint(1, 3), text)
    return f"{text} uwu"


COUNTING_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}


def solve_expression(text: str) -> int:
    """Evaluate a simple integer expression without using eval."""
    tree = ast.parse(text, mode="eval")

    def evaluate(node: ast.AST) -> int:
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, int)
            and not isinstance(node.value, bool)
        ):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in COUNTING_OPERATORS:
            return COUNTING_OPERATORS[type(node.op)](
                evaluate(node.left), evaluate(node.right)
            )
        raise ValueError("Unsupported expression")

    return evaluate(tree.body)


COUNTRY_NAMES = {
    "ad": "Andorra", "ae": "United Arab Emirates", "af": "Afghanistan",
    "ag": "Antigua and Barbuda", "ai": "Anguilla", "al": "Albania",
    "am": "Armenia", "ao": "Angola", "aq": "Antarctica",
    "ar": "Argentina", "as": "American Samoa", "at": "Austria",
    "au": "Australia", "aw": "Aruba", "ax": "Åland Islands",
    "az": "Azerbaijan",
    "ba": "Bosnia and Herzegovina", "bb": "Barbados",
    "bd": "Bangladesh", "be": "Belgium", "bf": "Burkina Faso",
    "bg": "Bulgaria", "bh": "Bahrain", "bi": "Burundi",
    "bj": "Benin", "bl": "Saint Barthélemy", "bm": "Bermuda",
    "bn": "Brunei", "bo": "Bolivia", "bq": "Caribbean Netherlands",
    "br": "Brazil", "bs": "Bahamas", "bt": "Bhutan",
    "bw": "Botswana", "by": "Belarus", "bz": "Belize",
    "ca": "Canada", "cc": "Cocos Islands", "cd": "DR Congo",
    "cf": "Central African Republic", "cg": "Republic of the Congo",
    "ch": "Switzerland", "ci": "Ivory Coast", "ck": "Cook Islands",
    "cl": "Chile", "cm": "Cameroon", "cn": "China",
    "co": "Colombia", "cr": "Costa Rica", "cu": "Cuba",
    "cv": "Cape Verde", "cw": "Curaçao", "cx": "Christmas Island",
    "cy": "Cyprus", "cz": "Czech Republic",
    "de": "Germany", "dj": "Djibouti", "dk": "Denmark",
    "dm": "Dominica", "do": "Dominican Republic", "dz": "Algeria",
    "ec": "Ecuador", "ee": "Estonia", "eg": "Egypt",
    "eh": "Western Sahara", "er": "Eritrea", "es": "Spain",
    "et": "Ethiopia",
    "fi": "Finland", "fj": "Fiji", "fk": "Falkland Islands",
    "fm": "Micronesia", "fo": "Faroe Islands", "fr": "France",
    "ga": "Gabon", "gb": "United Kingdom", "gd": "Grenada",
    "ge": "Georgia", "gf": "French Guiana", "gg": "Guernsey",
    "gh": "Ghana", "gi": "Gibraltar", "gl": "Greenland",
    "gm": "Gambia", "gn": "Guinea", "gp": "Guadeloupe",
    "gq": "Equatorial Guinea", "gr": "Greece",
    "gs": "South Georgia", "gt": "Guatemala", "gu": "Guam",
    "gw": "Guinea-Bissau", "gy": "Guyana",
    "hk": "Hong Kong", "hm": "Heard Island",
    "hn": "Honduras", "hr": "Croatia", "ht": "Haiti",
    "hu": "Hungary",
    "id": "Indonesia", "ie": "Ireland", "il": "Israel",
    "im": "Isle of Man", "in": "India", "io": "British Indian Ocean Territory",
    "iq": "Iraq", "ir": "Iran", "is": "Iceland", "it": "Italy",
    "je": "Jersey", "jm": "Jamaica", "jo": "Jordan", "jp": "Japan",
    "ke": "Kenya", "kg": "Kyrgyzstan", "kh": "Cambodia",
    "ki": "Kiribati", "km": "Comoros", "kn": "Saint Kitts and Nevis",
    "kp": "North Korea", "kr": "South Korea", "kw": "Kuwait",
    "ky": "Cayman Islands", "kz": "Kazakhstan",
    "la": "Laos", "lb": "Lebanon", "lc": "Saint Lucia",
    "li": "Liechtenstein", "lk": "Sri Lanka", "lr": "Liberia",
    "ls": "Lesotho", "lt": "Lithuania", "lu": "Luxembourg",
    "lv": "Latvia", "ly": "Libya",
    "ma": "Morocco", "mc": "Monaco", "md": "Moldova",
    "me": "Montenegro", "mf": "Saint Martin", "mg": "Madagascar",
    "mh": "Marshall Islands", "mk": "North Macedonia",
    "ml": "Mali", "mm": "Myanmar", "mn": "Mongolia",
    "mo": "Macau", "mp": "Northern Mariana Islands",
    "mq": "Martinique", "mr": "Mauritania", "ms": "Montserrat",
    "mt": "Malta", "mu": "Mauritius", "mv": "Maldives",
    "mw": "Malawi", "mx": "Mexico", "my": "Malaysia",
    "mz": "Mozambique",
    "na": "Namibia", "nc": "New Caledonia", "ne": "Niger",
    "nf": "Norfolk Island", "ng": "Nigeria", "ni": "Nicaragua",
    "nl": "Netherlands", "no": "Norway", "np": "Nepal",
    "nr": "Nauru", "nu": "Niue", "nz": "New Zealand",
    "om": "Oman",
    "pa": "Panama", "pe": "Peru", "pf": "French Polynesia",
    "pg": "Papua New Guinea", "ph": "Philippines", "pk": "Pakistan",
    "pl": "Poland", "pm": "Saint Pierre and Miquelon",
    "pn": "Pitcairn Islands", "pr": "Puerto Rico",
    "ps": "Palestine", "pt": "Portugal", "pw": "Palau",
    "py": "Paraguay",
    "qa": "Qatar",
    "re": "Réunion", "ro": "Romania", "rs": "Serbia",
    "ru": "Russia", "rw": "Rwanda",
    "sa": "Saudi Arabia", "sb": "Solomon Islands",
    "sc": "Seychelles", "sd": "Sudan", "se": "Sweden",
    "sg": "Singapore", "sh": "Saint Helena",
    "si": "Slovenia", "sj": "Svalbard and Jan Mayen",
    "sk": "Slovakia", "sl": "Sierra Leone",
    "sm": "San Marino", "sn": "Senegal", "so": "Somalia",
    "sr": "Suriname", "ss": "South Sudan",
    "st": "São Tomé and Príncipe", "sv": "El Salvador",
    "sx": "Sint Maarten", "sy": "Syria", "sz": "Eswatini",
    "tc": "Turks and Caicos Islands", "td": "Chad",
    "tf": "French Southern Territories", "tg": "Togo",
    "th": "Thailand", "tj": "Tajikistan", "tk": "Tokelau",
    "tl": "East Timor", "tm": "Turkmenistan", "tn": "Tunisia",
    "to": "Tonga", "tr": "Turkey", "tt": "Trinidad and Tobago",
    "tv": "Tuvalu", "tw": "Taiwan", "tz": "Tanzania",
    "ua": "Ukraine", "ug": "Uganda", "um": "U.S. Minor Outlying Islands",
    "us": "United States", "uy": "Uruguay", "uz": "Uzbekistan",
    "va": "Vatican City", "vc": "Saint Vincent and the Grenadines",
    "ve": "Venezuela", "vg": "British Virgin Islands",
    "vi": "U.S. Virgin Islands", "vn": "Vietnam", "vu": "Vanuatu",
    "wf": "Wallis and Futuna", "ws": "Samoa",
    "xk": "Kosovo",
    "ye": "Yemen", "yt": "Mayotte",
    "za": "South Africa", "zm": "Zambia", "zw": "Zimbabwe",
}

FLAG_DIFFICULTIES = {
    "easy": [
        "us", "gb", "ca", "fr", "de", "it", "es", "jp", "br", "au",
        "cn", "in", "ru", "kr", "mx", "za", "tr", "ar", "se", "no",
        "dk", "fi", "pt", "gr", "ie", "ch", "be", "nl",
    ],
    "medium": [
        "eg", "sa", "ae", "pl", "ua", "ro", "at", "hu", "cz", "il",
        "th", "vn", "ph", "my", "id", "sg", "nz", "cl", "co", "ve",
        "ma", "ng", "dz", "ke", "pk", "ir", "iq", "kz", "af", "is",
    ],
    "hard": [
        "al", "am", "az", "ba", "bg", "by", "cy", "ee", "ge", "hr",
        "lt", "lv", "md", "me", "mk", "mt", "rs", "si", "sk", "tn",
        "lb", "jo", "kw", "qa", "om", "uz", "tm", "kg", "tj", "mn",
        "np", "bd", "lk", "mm", "kh", "la", "bn", "pg", "uy", "py",
        "bo", "ec", "pe", "cr", "pa", "do", "ht", "tt", "bs", "bb",
        "bh", "ye", "sy", "sd", "er", "et", "ug", "tz", "mz", "zm",
        "na", "bw", "zw", "gh", "ci", "cm", "ga", "cg", "ao",
    ],
}

TRUTHS = [
    "What is the most embarrassing thing you've ever searched for online?",
    "What is the last lie you told?",
    "Who was your first crush?",
    "What is the weirdest thing you've ever eaten?",
    "What is one thing you'd never want your parents to find out?",
    "What is the most childish thing you still do?",
    "What is the biggest mistake you've made this year?",
    "Which person here would you trust with your phone unlocked?",
    "What is a secret talent you have?",
    "What is the pettiest reason you've ever disliked someone?",
    "What is the longest you've gone without showering?",
    "What is the most awkward thing that's happened to you in public?",
    "Have you ever pretended to be sick to avoid something?",
    "What is the last thing you cried about?",
    "What is your most irrational fear?",
    "What is a compliment you've never forgotten?",
]

DARES = [
    "Send the last meme in your camera roll.",
    "Type your next message using only your elbows.",
    "Change your nickname to something embarrassing for 10 minutes.",
    "Send a heart emoji to the last person you texted.",
    "Speak in third person for the next 5 minutes.",
    "Send the 5th photo in your gallery.",
    "Do your best impression of another person in the chat.",
    "Write a haiku about the last thing you ate.",
    "Send a voice message singing the chorus of a random song.",
    "Use only emojis for your next 3 messages.",
    "Tell the person above you one thing you like about them.",
    "Do 10 push-ups (or admit you skipped).",
    "Send a selfie with the silliest face you can make.",
    "Say the alphabet backwards in the chat.",
    "Change your status to 'I lost a dare' for 10 minutes.",
    "Compliment three people in this chat.",
]

WYR = [
    "Would you rather always be 10 minutes late or always 20 minutes early?",
    "Would you rather have unlimited money or unlimited time?",
    "Would you rather never use social media again or never eat your favorite food again?",
    "Would you rather be able to fly or be invisible?",
    "Would you rather live without music or without movies?",
    "Would you rather always speak in rhymes or always sing instead of talking?",
    "Would you rather have a pet dragon or a pet unicorn?",
    "Would you rather know how you die or when you die?",
    "Would you rather be famous for something embarrassing or unknown for something great?",
    "Would you rather never sleep again or sleep 16 hours a day?",
    "Would you rather eat only sweet food or only spicy food forever?",
    "Would you rather time travel to the past or the future?",
    "Would you rather have your search history public or your bank balance public?",
    "Would you rather be the funniest person in the room or the smartest?",
    "Would you rather lose your sense of taste or your sense of smell?",
    "Would you rather have to dance every time you hear music or never dance again?",
]

TRUTHS_R = [
    "What is the biggest turn-on for you?",
    "Have you ever had a crush on a friend's partner?",
    "What is the most spontaneous romantic thing you've done?",
    "What is a physical feature you notice first in someone?",
    "Have you ever kissed someone in public? Where?",
    "What is your love language, and why?",
    "What is the cheesiest pickup line that actually worked on you?",
    "What is the longest crush you've ever had?",
]

DARES_R = [
    "Send a flirty message to the last person you texted.",
    "Describe your ideal date in three sentences.",
    "Give the person above you a compliment that would make them blush.",
    "Send a heart emoji to the first person in this chat.",
    "Share the most romantic song in your playlist.",
    "Tell the chat your celebrity crush.",
    "Write a two-line love poem about the last thing you ate.",
    "Rate everyone in the chat out of 10 - out loud.",
]

WYR_R = [
    "Would you rather have a partner who is hilarious or one who is mysterious?",
    "Would you rather a slow dance in the rain or a surprise midnight drive?",
    "Would you rather receive a love letter or a surprise gift?",
    "Would you rather date someone famous or someone completely unknown?",
    "Would you rather have a partner who cooks for you or one who plans dates?",
    "Would you rather kiss on the first date or wait for the third?",
    "Would you rather a cozy night in or a wild night out with your partner?",
    "Would you rather be serenaded in public or surprised with breakfast in bed?",
]


class ProposalView(ui.DesignerView):
    """A yes/no prompt for marriage and adoption proposals."""

    def __init__(
        self,
        target_id: int,
        prompt: str,
        on_accept: Callable[[rum.Interaction], Awaitable[None]],
        on_decline: Callable[[rum.Interaction], Awaitable[None]],
    ) -> None:
        self.target_id = target_id
        self.on_accept = on_accept
        self.on_decline = on_decline

        accept = ui.Button(label="Accept", style=rum.ButtonStyle.success)
        decline = ui.Button(label="Decline", style=rum.ButtonStyle.danger)
        accept.callback = self.accept
        decline.callback = self.decline

        block = container(prompt)
        block.add_row(accept, decline)
        super().__init__(block, timeout=60, store=True)

    async def _check(self, interaction: rum.Interaction) -> bool:
        if interaction.user.id != self.target_id:
            await interaction.response.send_message(
                "This isn't your proposal!", ephemeral=True
            )
            return False
        return True

    async def accept(self, interaction: rum.Interaction) -> None:
        if await self._check(interaction):
            await self.on_accept(interaction)

    async def decline(self, interaction: rum.Interaction) -> None:
        if await self._check(interaction):
            await self.on_decline(interaction)

    async def on_timeout(self) -> None:
        if self.message is None:
            return
        with suppress(rum.HTTPException):
            await self.message.edit(view=card("💤 This proposal has expired."))


class TicTacToe(ui.DesignerView):
    WINNING_LINES = (
        (0, 1, 2),
        (3, 4, 5),
        (6, 7, 8),
        (0, 3, 6),
        (1, 4, 7),
        (2, 5, 8),
        (0, 4, 8),
        (2, 4, 6),
    )

    def __init__(
        self,
        author: rum.Member,
        opponent: rum.Member,
        board: list[str] | None = None,
        turn: rum.Member | None = None,
        result: str | None = None,
    ) -> None:
        self.author = author
        self.opponent = opponent
        self.board = board or ["\u200b"] * 9
        self.turn = turn or author
        self.result = result

        buttons = [self._button(index) for index in range(9)]

        if result:
            status = result
        else:
            mark = "❌" if self.turn == self.author else "⭕"
            status = f"{mark} It's {self.turn.mention}'s turn"

        block = container(
            f"## Tic Tac Toe\n**{author}** vs **{opponent}**\n{status}"
        )
        for row in range(3):
            block.add_row(*buttons[row * 3 : (row + 1) * 3])

        super().__init__(block, timeout=180, store=True)

    def _button(self, index: int) -> ui.Button:
        mark = self.board[index]
        if mark == "X":
            style = rum.ButtonStyle.success
        elif mark == "O":
            style = rum.ButtonStyle.danger
        else:
            style = rum.ButtonStyle.secondary

        button = ui.Button(
            label=mark,
            style=style,
            disabled=bool(self.result) or mark != "\u200b",
        )
        button.callback = self._callback(index)
        return button

    def _callback(self, index: int):
        async def callback(interaction: rum.Interaction) -> None:
            await self.place(interaction, index)

        return callback

    def winner(self, board: list[str]) -> rum.Member | str | None:
        for first, second, third in self.WINNING_LINES:
            if board[first] == board[second] == board[third] != "\u200b":
                return self.author if board[first] == "X" else self.opponent

        return "tie" if "\u200b" not in board else None

    async def place(self, interaction: rum.Interaction, index: int) -> None:
        if interaction.user.id not in (self.author.id, self.opponent.id):
            await interaction.response.send_message(
                "You're not part of this game!", ephemeral=True
            )
            return

        if interaction.user.id != self.turn.id:
            await interaction.response.send_message(
                f"It's {self.turn.mention}'s turn!", ephemeral=True
            )
            return

        if self.board[index] != "\u200b":
            await interaction.response.send_message(
                "That spot is already taken!", ephemeral=True
            )
            return

        board = list(self.board)
        board[index] = "X" if interaction.user.id == self.author.id else "O"

        winner = self.winner(board)
        if winner is None:
            turn = self.opponent if self.turn == self.author else self.author
            result = None
        else:
            turn = self.turn
            result = (
                "Nobody won, it's a **tie**!"
                if winner == "tie"
                else f"{winner.mention} won!"
            )

        await interaction.response.edit_message(
            view=TicTacToe(self.author, self.opponent, board, turn, result)
        )


RPS_CHOICES = {"rock": "🪨", "paper": "📰", "scissors": "✂️"}
RPS_BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}


class RockPaperScissors(ui.DesignerView):
    def __init__(
        self,
        author: rum.Member,
        opponent: rum.Member,
        chosen: dict[int, str] | None = None,
        result: str | None = None,
    ) -> None:
        self.author = author
        self.opponent = opponent
        self.chosen = dict(chosen or {})
        self.result = result

        buttons = []
        for choice, emoji in RPS_CHOICES.items():
            button = ui.Button(
                label=choice.title(), emoji=emoji, disabled=bool(result)
            )
            button.callback = self._callback(choice)
            buttons.append(button)

        if result:
            status = result
        elif self.chosen:
            status = (
                f"**{len(self.chosen)}/2** players have chosen. "
                "Choices stay hidden until both pick."
            )
        else:
            status = "Both players pick a choice. Choices stay hidden until both pick."

        block = container(
            f"## Rock Paper Scissors\n**{author}** vs **{opponent}**\n{status}"
        )
        block.add_row(*buttons)

        super().__init__(block, timeout=180, store=True)

    def _callback(self, choice: str):
        async def callback(interaction: rum.Interaction) -> None:
            await self.pick(interaction, choice)

        return callback

    async def pick(self, interaction: rum.Interaction, choice: str) -> None:
        if interaction.user.id not in (self.author.id, self.opponent.id):
            await interaction.response.send_message(
                "You're not part of this game!", ephemeral=True
            )
            return

        if interaction.user.id in self.chosen:
            await interaction.response.send_message(
                "You already picked a choice!", ephemeral=True
            )
            return

        chosen = dict(self.chosen)
        chosen[interaction.user.id] = choice

        if len(chosen) < 2:
            await interaction.response.edit_message(
                view=RockPaperScissors(self.author, self.opponent, chosen)
            )
            return

        author_choice = chosen[self.author.id]
        opponent_choice = chosen[self.opponent.id]

        if author_choice == opponent_choice:
            result = (
                f"It's a **tie**! You both chose "
                f"**{author_choice} {RPS_CHOICES[author_choice]}**"
            )
        elif RPS_BEATS[author_choice] == opponent_choice:
            result = (
                f"**{self.author}** won with "
                f"**{author_choice} {RPS_CHOICES[author_choice]}**"
            )
        else:
            result = (
                f"**{self.opponent}** won with "
                f"**{opponent_choice} {RPS_CHOICES[opponent_choice]}**"
            )

        await interaction.response.edit_message(
            view=RockPaperScissors(self.author, self.opponent, chosen, result)
        )


class Fun(commands.Cog):
    """Fun commands to spice up your chat."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------ text fun

    @commands.command(name="8ball", aliases=["8b"])
    async def eight_ball(self, ctx: ElinaContext, *, question: str) -> None:
        """Ask the magic 8ball a question"""
        await ctx.show(
            card(
                f"## 🎱 Magic 8 Ball\n"
                f"**Question**: {question}\n"
                f"**Answer**: {random.choice(MAGIC_8BALL)}"
            )
        )

    @commands.command(name="choose")
    async def choose(self, ctx: ElinaContext, *, options: str) -> None:
        """Choose between multiple options (separate with commas)"""
        choices = [option.strip() for option in options.split(",") if option.strip()]
        if len(choices) < 2:
            await ctx.warn(
                "Please provide at least 2 options separated by commas"
            )
            return

        listing = "\n".join(f"• {choice}" for choice in choices)
        await ctx.show(
            card(
                f"## Choose\n**Options**\n{listing}"
                f"\n{{separator.small}}\n**Choice**: {random.choice(choices)}"
            )
        )

    @commands.command(name="emojify")
    async def emojify(self, ctx: ElinaContext, *, text: str) -> None:
        """Convert text to regional indicator emojis"""
        if len(text) > 100:
            await ctx.warn("Text must be 100 characters or less")
            return

        result = " ".join(
            chr(0x1F1E6 + ord(char.lower()) - ord("a"))
            if "a" <= char.lower() <= "z"
            else char
            for char in text
        )
        await ctx.show(card(f"## Emojified Text\n{result}"))

    @commands.command(name="reversetext")
    async def reversetext(self, ctx: ElinaContext, *, text: str) -> None:
        """Reverse any text"""
        if len(text) > 1000:
            await ctx.warn("Text must be 1000 characters or less")
            return

        await ctx.show(
            card(
                f"## Reversed Text\n"
                f"**Original**: {text}\n"
                f"**Reversed**: {text[::-1]}"
            )
        )

    @commands.command(name="uwuify")
    async def uwuify(self, ctx: ElinaContext, *, msg: str) -> None:
        """Uwuify a message."""
        if len(msg) > 500:
            await ctx.warn("Text must be 500 characters or less")
            return

        await ctx.show(card(f"## Uwuified\n{uwuify(msg)}"))

    @commands.command(name="coinflip", aliases=["flip"])
    async def coinflip(self, ctx: ElinaContext, times: int = 1) -> None:
        """Flip a coin one or more times"""
        if not 1 <= times <= 100:
            await ctx.warn("Can only flip between 1 and 100 coins")
            return

        results = [random.choice(["Heads", "Tails"]) for _ in range(times)]
        if times == 1:
            text = f"## Coin Flip\n🪙 The coin landed on **{results[0]}**!"
        else:
            heads = results.count("Heads")
            tails = results.count("Tails")
            text = (
                f"## Coin Flip\n🪙 Flipped **{times}** coins"
                f"\n**Heads**: {heads}\n**Tails**: {tails}"
            )

        await ctx.show(card(text))

    @commands.command(name="password")
    async def password(self, ctx: ElinaContext, length: int = 16) -> None:
        """Generate a random secure password"""
        if not 8 <= length <= 100:
            await ctx.warn("Password length must be between 8 and 100")
            return

        characters = string.ascii_letters + string.digits + "!@#$%^&*"
        password = "".join(random.choice(characters) for _ in range(length))
        await ctx.show(
            card(
                f"## Password Generator\n||`{password}`||"
                f"\n-# Click to reveal the password"
            )
        )

    # ---------------------------------------------------------- randomizers

    @commands.command(name="howgay", aliases=["gay"])
    async def howgay(
        self, ctx: ElinaContext, member: MemberOrUser = None
    ) -> None:
        """Check how gay a member is."""
        member = member or ctx.author
        await ctx.show(
            card(
                f"## How Gay?\n"
                f"{member.mention} is **{random.randint(1, 100)}%** gay 🌈"
            )
        )

    @commands.command(name="howlesbian", aliases=["lesbian"])
    async def howlesbian(
        self, ctx: ElinaContext, member: MemberOrUser = None
    ) -> None:
        """Check how much of a lesbian a member is."""
        member = member or ctx.author
        await ctx.show(
            card(
                f"## How Lesbian?\n"
                f"{member.mention} is **{random.randint(1, 100)}%** lesbian 🏳️‍🌈"
            )
        )

    @commands.command(name="howdumb", aliases=["dumb"])
    async def howdumb(
        self, ctx: ElinaContext, member: MemberOrUser = None
    ) -> None:
        """Check how dumb a member is."""
        member = member or ctx.author
        await ctx.show(
            card(
                f"## How Dumb?\n"
                f"{member.mention} is **{random.randint(1, 100)}%** dumb 🤪"
            )
        )

    @commands.command(name="ship", aliases=["love"])
    @in_guild
    async def ship(
        self,
        ctx: ElinaContext,
        member: rum.Member,
        other: rum.Member = None,
    ) -> None:
        """Calculate the compatibility between two members."""
        other = other or ctx.author
        if member.id == other.id:
            await ctx.warn("You can't ship someone with themselves!")
            return

        percent = score("-".join(sorted((str(member.id), str(other.id)))))
        first, second = member.display_name, other.display_name
        ship_name = (
            first[: max(1, len(first) // 2)] + second[len(second) // 2 :]
        ).title()

        if percent >= 90:
            verdict = "Soulmates! 💞"
        elif percent >= 75:
            verdict = "Great match! 💖"
        elif percent >= 50:
            verdict = "There's potential. 💛"
        elif percent >= 25:
            verdict = "Maybe just friends. 🧡"
        else:
            verdict = "Not meant to be. 💔"

        await ctx.show(
            card(
                f"## Ship\n"
                f"**{first}** + **{second}**\n"
                f"{progress_bar(percent)} **{percent}%**\n"
                f"**Ship name**: {ship_name}\n"
                f"{verdict}"
            )
        )

    @commands.command(name="rate")
    async def rate(self, ctx: ElinaContext, *, thing: str) -> None:
        """Rate anything out of 100."""
        percent = score(thing.lower().strip())

        if percent >= 90:
            verdict = "Absolutely elite."
        elif percent >= 75:
            verdict = "Pretty great."
        elif percent >= 50:
            verdict = "Solid, not spectacular."
        elif percent >= 25:
            verdict = "Needs work."
        else:
            verdict = "Rough."

        await ctx.show(
            card(
                f"## Rate\n"
                f"**{thing}**\n"
                f"{progress_bar(percent)} **{percent}/100**\n"
                f"{verdict}"
            )
        )

    # ----------------------------------------------------------------- vape

    @commands.group(name="vape", aliases=["juul"], invoke_without_command=True)
    @commands.cooldown(1, 5, commands.BucketType.member)
    async def vape(self, ctx: ElinaContext) -> None:
        """Check what vape flavor you have enabled."""
        await ensure_schema(self.bot)
        record = await self.bot.database.fetchone(
            "SELECT flavor, hits FROM fun_vape WHERE user_id = ?",
            (ctx.author.id,),
        )
        if record is None:
            await ctx.warn(
                f"You don't have a vape! Use "
                f"`{ctx.clean_prefix}vape flavor <flavor>` to get a vape."
            )
            return

        await ctx.show(
            card(
                f"## Your Vape\n"
                f"**Flavor**: {record['flavor']}\n"
                f"**Hits**: {record['hits']}"
            )
        )

    @vape.command(name="flavors", aliases=["flavours"])
    @commands.cooldown(1, 5, commands.BucketType.member)
    async def vape_flavors(self, ctx: ElinaContext) -> None:
        """See a list of vape flavors."""
        listing = "\n".join(f"> {flavor}" for flavor in VAPE_FLAVORS)
        await ctx.show(card(f"## Available Vape Flavors\n{listing}"))

    @vape.command(name="hit", aliases=["smoke"])
    @commands.cooldown(1, 5, commands.BucketType.member)
    async def vape_hit(self, ctx: ElinaContext) -> None:
        """Hit your vape."""
        await ensure_schema(self.bot)
        record = await self.bot.database.fetchone(
            "SELECT flavor, hits FROM fun_vape WHERE user_id = ?",
            (ctx.author.id,),
        )
        if record is None:
            await ctx.warn(
                f"You don't have a **vape**. Use "
                f"`{ctx.clean_prefix}vape flavor <flavor>` to get a vape."
            )
            return

        hits = record["hits"] + 1
        await self.bot.database.execute(
            "UPDATE fun_vape SET hits = ? WHERE user_id = ?",
            (hits, ctx.author.id),
        )
        await ctx.approve(
            f"Hit your **{record['flavor']}** vape. "
            f"You now have **{hits}** hits."
        )

    @vape.command(name="flavor", aliases=["flavour", "set"])
    @commands.cooldown(1, 5, commands.BucketType.member)
    async def vape_flavor(self, ctx: ElinaContext, *, flavor: str = None) -> None:
        """Set your vape flavor."""
        if flavor is None:
            await ctx.warn("Provide a flavor, for example `vape flavor Mango`.")
            return

        flavor = flavor.title()
        if flavor not in VAPE_FLAVORS:
            await ctx.warn(
                "Invalid flavor. Valid flavors are: " + ", ".join(VAPE_FLAVORS)
            )
            return

        await ensure_schema(self.bot)
        await self.bot.database.execute(
            """
            INSERT INTO fun_vape (user_id, flavor, hits) VALUES (?, ?, 0)
            ON CONFLICT (user_id) DO UPDATE SET flavor = excluded.flavor
            """,
            (ctx.author.id, flavor),
        )
        await ctx.approve(f"Your vape flavor has been set to **{flavor}**.")

    # ---------------------------------------------------------------- blunt

    @commands.group(name="blunt", aliases=["joint"], invoke_without_command=True)
    async def blunt(self, ctx: ElinaContext) -> None:
        """Smoke a blunt."""
        await ctx.send_group_help(ctx.command)

    @blunt.command(name="light", aliases=["broll"])
    @commands.cooldown(1, 5, commands.BucketType.member)
    @in_guild
    async def blunt_light(self, ctx: ElinaContext) -> None:
        """Light the blunt."""
        await ensure_schema(self.bot)
        record = await self.bot.database.fetchone(
            "SELECT user_id, hits, passes FROM fun_blunt WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if record:
            user = ctx.guild.get_member(record["user_id"])
            await ctx.warn(
                f"A blunt is already held by **{user or record['user_id']}**"
                f"\n> It has been hit **{record['hits']}** times and "
                f"passed **{record['passes']}** times"
            )
            return

        await self.bot.database.execute(
            "INSERT INTO fun_blunt (guild_id, user_id) VALUES (?, ?)",
            (ctx.guild.id, ctx.author.id),
        )
        await ctx.approve(
            f"Lit up a blunt.\n> Use `{ctx.clean_prefix}blunt hit` to smoke it."
        )

    @blunt.command(name="pass", aliases=["give"], usage="@member")
    @commands.cooldown(1, 5, commands.BucketType.member)
    @in_guild
    async def blunt_pass(self, ctx: ElinaContext, member: rum.Member) -> None:
        """Pass the blunt to another member."""
        await ensure_schema(self.bot)
        record = await self.bot.database.fetchone(
            "SELECT user_id, passes FROM fun_blunt WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if not record:
            await ctx.warn(
                f"There is no **blunt** to pass\n> Use "
                f"`{ctx.clean_prefix}blunt light` to roll one up"
            )
            return

        if record["user_id"] != ctx.author.id:
            holder = ctx.guild.get_member(record["user_id"])
            await ctx.warn(
                f"You don't have the blunt!\n> Steal it from "
                f"**{holder or record['user_id']}** first!"
            )
            return

        if member.id == ctx.author.id:
            await ctx.warn("You can't pass the blunt to **yourself**!")
            return

        await self.bot.database.execute(
            "UPDATE fun_blunt SET user_id = ?, passes = passes + 1 WHERE guild_id = ?",
            (member.id, ctx.guild.id),
        )
        await ctx.approve(
            f"The **blunt** has been passed to **{member}**!\n> It has been "
            f"passed around **{record['passes'] + 1}** times"
        )

    @blunt.command(name="steal", aliases=["take"])
    @commands.cooldown(1, 5, commands.BucketType.member)
    @in_guild
    async def blunt_steal(self, ctx: ElinaContext) -> None:
        """Steal the blunt from another member."""
        await ensure_schema(self.bot)
        record = await self.bot.database.fetchone(
            "SELECT user_id FROM fun_blunt WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if not record:
            await ctx.warn(
                f"There is no **blunt** to steal!\n> Use "
                f"`{ctx.clean_prefix}blunt light` to roll one up!"
            )
            return

        if record["user_id"] == ctx.author.id:
            await ctx.warn(
                f"You already have the blunt!\n> Use "
                f"`{ctx.clean_prefix}blunt pass` to pass it to someone else!"
            )
            return

        holder = ctx.guild.get_member(record["user_id"])
        if random.randint(1, 100) <= 50:
            await ctx.warn(f"**{holder or record['user_id']}** is hogging the blunt!")
            return

        await self.bot.database.execute(
            "UPDATE fun_blunt SET user_id = ? WHERE guild_id = ?",
            (ctx.author.id, ctx.guild.id),
        )
        await ctx.approve(
            f"You just stole the **blunt** from "
            f"**{holder or record['user_id']}**!"
        )

    @blunt.command(name="hit", aliases=["smoke", "chief"])
    @commands.cooldown(1, 5, commands.BucketType.member)
    @in_guild
    async def blunt_hit(self, ctx: ElinaContext) -> None:
        """Hit the blunt."""
        await ensure_schema(self.bot)
        record = await self.bot.database.fetchone(
            "SELECT user_id, hits, members FROM fun_blunt WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if not record:
            await ctx.warn(
                f"There is no **blunt** to hit\n> Use "
                f"`{ctx.clean_prefix}blunt light` to roll one up"
            )
            return

        if record["user_id"] != ctx.author.id:
            holder = ctx.guild.get_member(record["user_id"])
            await ctx.warn(
                f"You don't have the **blunt**!\n> Steal it from "
                f"**{holder or record['user_id']}** first!"
            )
            return

        members = json.loads(record["members"] or "[]")
        if ctx.author.id not in members:
            members.append(ctx.author.id)

        hits = record["hits"] + 1
        if hits >= 10 and random.randint(1, 100) <= 25:
            await self.bot.database.execute(
                "DELETE FROM fun_blunt WHERE guild_id = ?", (ctx.guild.id,)
            )
            await ctx.approve(
                f"The **blunt** burned out after **{hits}** hits by "
                f"**{len(members)}** members"
            )
            return

        await self.bot.database.execute(
            "UPDATE fun_blunt SET hits = ?, members = ? WHERE guild_id = ?",
            (hits, json.dumps(members), ctx.guild.id),
        )
        await ctx.approve(
            f"You just hit the blunt!\n> It has been hit **{hits}** times by "
            f"**{len(members)}** members!"
        )

    # ----------------------------------------------------------- impersonate

    @commands.command(name="impersonate", aliases=["mock"], usage="@member <content>")
    @commands.has_permissions(manage_webhooks=True)
    @commands.bot_has_permissions(manage_webhooks=True)
    @in_guild
    async def impersonate(
        self, ctx: ElinaContext, member: rum.Member, *, content: str
    ) -> None:
        """Make a user say something."""
        if member.id == self.bot.user.id:
            await ctx.warn("You cannot **impersonate** me.")
            return

        await TouchableMember().check(ctx, member)
        webhook = await ctx.channel.create_webhook(
            name=member.display_name,
            reason=f"{ctx.author} used impersonate",
        )
        try:
            with suppress(rum.HTTPException, rum.Forbidden):
                await ctx.message.delete()
            await webhook.send(
                content,
                username=member.display_name,
                avatar_url=member.display_avatar.url,
            )
        except rum.HTTPException as error:
            await ctx.warn(f"An error occurred:\n{error}")
        finally:
            with suppress(rum.HTTPException):
                await webhook.delete(reason=f"{ctx.author} used impersonate")


class Games(commands.Cog):
    """Games to play with other members."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(aliases=["ttt"])
    @commands.max_concurrency(1, commands.BucketType.member)
    @in_guild
    async def tictactoe(self, ctx: ElinaContext, opponent: rum.Member) -> None:
        """Play Tic Tac Toe with another member."""
        if opponent == ctx.author:
            await ctx.warn("You can't play against **yourself**")
            return
        if opponent.bot:
            await ctx.warn("You can't play against **bots**")
            return

        await ctx.show(TicTacToe(ctx.author, opponent))

    @commands.command(aliases=["rps"])
    @commands.max_concurrency(1, commands.BucketType.member)
    @in_guild
    async def rockpaperscissors(
        self, ctx: ElinaContext, opponent: rum.Member
    ) -> None:
        """Play Rock Paper Scissors with another member."""
        if opponent == ctx.author:
            await ctx.warn("You can't play against **yourself**")
            return
        if opponent.bot:
            await ctx.warn("You can't play against **bots**")
            return

        await ctx.show(RockPaperScissors(ctx.author, opponent))

    @commands.command(aliases=["guessflag", "flagguess"])
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def flag(self, ctx: ElinaContext, difficulty: str = "medium") -> None:
        """Play a flag guessing game.
        Difficulty options: easy, medium, hard
        """
        difficulty = difficulty.lower()
        if difficulty not in FLAG_DIFFICULTIES:
            await ctx.warn("Invalid difficulty! Choose: `easy`, `medium`, or `hard`")
            return

        country_code = random.choice(FLAG_DIFFICULTIES[difficulty])
        country = COUNTRY_NAMES[country_code]

        message = await ctx.reply(
            view=card(
                f"## Guess the Flag!\n"
                f"**Difficulty**: {difficulty.title()}\n"
                f"# {flag_emoji(country_code)}\n"
                f"You have **30 seconds** to guess the country.\n"
                f"*Type your answer in the chat.*"
            ),
            mention_author=False,
        )

        def check(candidate: rum.Message) -> bool:
            return (
                candidate.author.id == ctx.author.id
                and candidate.channel.id == ctx.channel.id
                and normalize(candidate.content)
                in {normalize(country), country_code}
            )

        try:
            await self.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            await message.edit(
                view=card(
                    f"## Guess the Flag!\n"
                    f"# {flag_emoji(country_code)}\n"
                    f"⏰ Time's up! The answer was **{country}**"
                )
            )
        else:
            await message.edit(
                view=card(
                    f"## Guess the Flag!\n"
                    f"# {flag_emoji(country_code)}\n"
                    f"✅ Correct! The answer was **{country}**"
                )
            )

    async def _question(
        self, ctx: ElinaContext, kind: str, rating: str
    ) -> None:
        rating = rating.lower()
        if rating not in ("pg13", "r"):
            await ctx.warn("Rating must be either pg13 or r")
            return

        is_nsfw = getattr(ctx.channel, "is_nsfw", lambda: False)()
        if rating == "r" and not is_nsfw:
            await ctx.warn("R-rated questions can only be used in NSFW channels!")
            return

        banks = {
            "truth": (TRUTHS, TRUTHS_R, "Truth"),
            "dare": (DARES, DARES_R, "Dare"),
            "wyr": (WYR, WYR_R, "Would You Rather..."),
        }
        general, spicy, title = banks[kind]
        question = random.choice(spicy if rating == "r" else general)

        await ctx.show(
            card(
                f"## {title}\n"
                f"{question}\n"
                f"{{separator.small}}\n"
                f"*Rating: {rating.upper()}*"
            )
        )

    @commands.command(name="truth")
    async def truth(self, ctx: ElinaContext, rating: str = "pg13") -> None:
        """Get a random truth question

        Rating can be pg13 or r (NSFW channels only)"""
        await self._question(ctx, "truth", rating)

    @commands.command(name="dare")
    async def dare(self, ctx: ElinaContext, rating: str = "pg13") -> None:
        """Get a random dare

        Rating can be pg13 or r (NSFW channels only)"""
        await self._question(ctx, "dare", rating)

    @commands.command(name="wyr", aliases=["wouldyourather"])
    async def wyr(self, ctx: ElinaContext, rating: str = "pg13") -> None:
        """Get a random would you rather question

        Rating can be pg13 or r (NSFW channels only)"""
        await self._question(ctx, "wyr", rating)


class Family(commands.Cog):
    """Marry, adopt and build a family with other members."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # -------------------------------------------------------------- marriage

    @commands.command(name="marry")
    @in_guild
    async def marry(self, ctx: ElinaContext, member: rum.Member) -> None:
        """Propose marriage to another member"""
        if member.id == ctx.author.id:
            await ctx.warn("You cannot marry yourself!")
            return
        if member.bot:
            await ctx.warn("You cannot marry a bot!")
            return

        await ensure_schema(self.bot)
        existing = await self.bot.database.fetchone(
            "SELECT partner_id FROM fun_marriage WHERE user_id = ? AND active = 1",
            (ctx.author.id,),
        )
        if existing:
            await ctx.warn("You are already married!")
            return

        partner_married = await self.bot.database.fetchone(
            "SELECT partner_id FROM fun_marriage WHERE user_id = ? AND active = 1",
            (member.id,),
        )
        if partner_married:
            await ctx.warn(f"**{member.name}** is already married!")
            return

        related = await self.bot.database.fetchone(
            """
            SELECT relationship FROM fun_family
            WHERE (user_id = ? AND related_id = ?)
            OR (user_id = ? AND related_id = ?)
            """,
            (ctx.author.id, member.id, member.id, ctx.author.id),
        )
        if related:
            await ctx.warn("You cannot marry a family member!")
            return

        async def accept(interaction: rum.Interaction) -> None:
            current = await self.bot.database.fetchone(
                "SELECT partner_id FROM fun_marriage WHERE user_id = ? AND active = 1",
                (ctx.author.id,),
            )
            if current:
                await interaction.response.edit_message(
                    view=card("💔 This proposal is no longer valid.")
                )
                return

            now = int(datetime.now(timezone.utc).timestamp())
            await self.bot.database.executemany(
                """
                INSERT OR REPLACE INTO fun_marriage
                (user_id, partner_id, marriage_date, active)
                VALUES (?, ?, ?, 1)
                """,
                [
                    (ctx.author.id, member.id, now),
                    (member.id, ctx.author.id, now),
                ],
            )
            await interaction.response.edit_message(
                view=card(
                    f"💝 {ctx.author.mention} and {member.mention} "
                    "are now married!"
                )
            )

        async def decline(interaction: rum.Interaction) -> None:
            await interaction.response.edit_message(
                view=card(f"💔 {member.mention} declined the proposal")
            )

        await ctx.show(
            ProposalView(
                member.id,
                f"💍 {ctx.author.mention} has proposed to {member.mention}! "
                "Do you accept?",
                accept,
                decline,
            )
        )

    @commands.command(name="divorce")
    @in_guild
    async def divorce(self, ctx: ElinaContext, member: rum.Member) -> None:
        """Divorce your spouse"""
        await ensure_schema(self.bot)
        marriage = await self.bot.database.fetchone(
            """
            SELECT partner_id FROM fun_marriage
            WHERE user_id = ? AND partner_id = ? AND active = 1
            """,
            (ctx.author.id, member.id),
        )
        if not marriage:
            await ctx.warn("You are not married to this person!")
            return

        await self.bot.database.execute(
            """
            UPDATE fun_marriage SET active = 0
            WHERE (user_id = ? AND partner_id = ?)
            OR (user_id = ? AND partner_id = ?)
            """,
            (ctx.author.id, member.id, member.id, ctx.author.id),
        )
        await ctx.approve(
            f"💔 {ctx.author.mention} has divorced {member.mention}"
        )

    @commands.command(name="marriage")
    @in_guild
    async def marriage(
        self, ctx: ElinaContext, member: rum.Member = None
    ) -> None:
        """View marriage status"""
        member = member or ctx.author
        await ensure_schema(self.bot)

        marriages = await self.bot.database.fetchall(
            """
            SELECT partner_id, marriage_date FROM fun_marriage
            WHERE user_id = ? AND active = 1 ORDER BY marriage_date
            """,
            (member.id,),
        )
        if not marriages:
            await ctx.warn(f"**{member.name}** is not married")
            return

        entries = "\n".join(
            f"**<@{record['partner_id']}>** - since "
            f"{format_date(record['marriage_date'])}"
            for record in marriages
        )
        await ctx.show(card(f"## {member.name}'s Marriage Status\n{entries}"))

    @commands.command(name="spouses")
    @in_guild
    async def spouses(
        self, ctx: ElinaContext, member: rum.Member = None
    ) -> None:
        """List all current spouses"""
        member = member or ctx.author
        await ensure_schema(self.bot)

        spouses = await self.bot.database.fetchall(
            """
            SELECT partner_id, marriage_date FROM fun_marriage
            WHERE user_id = ? AND active = 1 ORDER BY marriage_date
            """,
            (member.id,),
        )
        if not spouses:
            await ctx.warn(f"**{member.name}** is not married to anyone")
            return

        entries = "\n".join(
            f"**<@{record['partner_id']}>** - married since "
            f"{format_date(record['marriage_date'])}"
            for record in spouses
        )
        await ctx.show(card(f"## {member.name}'s Spouses\n{entries}"))

    # ---------------------------------------------------------------- family

    @commands.command(name="adopt")
    @in_guild
    async def adopt(self, ctx: ElinaContext, member: rum.Member) -> None:
        """Adopt another member"""
        if member.id == ctx.author.id:
            await ctx.warn("You cannot adopt yourself!")
            return
        if member.bot:
            await ctx.warn("You cannot adopt a bot!")
            return

        await ensure_schema(self.bot)
        existing = await self.bot.database.fetchone(
            """
            SELECT relationship FROM fun_family
            WHERE (user_id = ? AND related_id = ?)
            OR (user_id = ? AND related_id = ?)
            """,
            (ctx.author.id, member.id, member.id, ctx.author.id),
        )
        if existing:
            await ctx.warn("You are already family!")
            return

        married = await self.bot.database.fetchone(
            """
            SELECT partner_id FROM fun_marriage
            WHERE ((user_id = ? AND partner_id = ?)
            OR (user_id = ? AND partner_id = ?)) AND active = 1
            """,
            (ctx.author.id, member.id, member.id, ctx.author.id),
        )
        if married:
            await ctx.warn("You cannot adopt your spouse!")
            return

        async def accept(interaction: rum.Interaction) -> None:
            await self.bot.database.executemany(
                """
                INSERT OR REPLACE INTO fun_family
                (user_id, related_id, relationship)
                VALUES (?, ?, ?)
                """,
                [
                    (ctx.author.id, member.id, "parent"),
                    (member.id, ctx.author.id, "child"),
                ],
            )
            await interaction.response.edit_message(
                view=card(
                    f"👨‍👦 {ctx.author.mention} has adopted {member.mention}!"
                )
            )

        async def decline(interaction: rum.Interaction) -> None:
            await interaction.response.edit_message(
                view=card(f"😢 {member.mention} declined the adoption")
            )

        await ctx.show(
            ProposalView(
                member.id,
                f"👶 {ctx.author.mention} wants to adopt {member.mention}! "
                "Do you accept?",
                accept,
                decline,
            )
        )

    @commands.command(name="disown")
    @in_guild
    async def disown(self, ctx: ElinaContext, member: rum.Member) -> None:
        """Disown an adopted member"""
        await ensure_schema(self.bot)
        relationship = await self.bot.database.fetchone(
            """
            SELECT relationship FROM fun_family
            WHERE user_id = ? AND related_id = ?
            """,
            (ctx.author.id, member.id),
        )
        if not relationship or relationship["relationship"] != "parent":
            await ctx.warn("This person is not your child!")
            return

        await self.bot.database.execute(
            """
            DELETE FROM fun_family
            WHERE (user_id = ? AND related_id = ?)
            OR (user_id = ? AND related_id = ?)
            """,
            (ctx.author.id, member.id, member.id, ctx.author.id),
        )
        await ctx.approve(
            f"😢 {ctx.author.mention} has disowned {member.mention}"
        )

    @commands.group(name="family", invoke_without_command=True)
    @in_guild
    async def family(
        self, ctx: ElinaContext, member: rum.Member = None
    ) -> None:
        """View family information"""
        member = member or ctx.author
        await ensure_schema(self.bot)

        records = await self.bot.database.fetchall(
            """
            SELECT related_id, relationship FROM fun_family
            WHERE user_id = ?
            """,
            (member.id,),
        )
        if not records:
            await ctx.warn(f"**{member.name}** has no family")
            return

        lines = [f"## {member.name}'s Family"]
        for relation in ("parent", "child", "sibling"):
            ids = [
                record["related_id"]
                for record in records
                if record["relationship"] == relation
            ]
            if ids:
                lines.append(
                    f"**{relation.title()}s**: "
                    + ", ".join(f"<@{member_id}>" for member_id in ids)
                )

        await ctx.show(card("\n".join(lines)))

    @family.command(name="leave")
    @in_guild
    async def family_leave(self, ctx: ElinaContext) -> None:
        """Leave your family"""
        await ensure_schema(self.bot)
        family = await self.bot.database.fetchall(
            """
            SELECT related_id FROM fun_family WHERE user_id = ?
            """,
            (ctx.author.id,),
        )
        if not family:
            await ctx.warn("You don't have a family to leave!")
            return

        await self.bot.database.execute(
            "DELETE FROM fun_family WHERE user_id = ? OR related_id = ?",
            (ctx.author.id, ctx.author.id),
        )
        await ctx.approve(f"👋 {ctx.author.mention} has left their family")

    @family.command(name="profile")
    @in_guild
    async def family_profile(
        self, ctx: ElinaContext, *, bio: str = None
    ) -> None:
        """Set or view family profile"""
        await ensure_schema(self.bot)

        if bio:
            await self.bot.database.execute(
                """
                INSERT INTO fun_profile (user_id, bio) VALUES (?, ?)
                ON CONFLICT (user_id) DO UPDATE SET bio = excluded.bio
                """,
                (ctx.author.id, bio),
            )
            await ctx.approve("Updated family profile!")
            return

        profile = await self.bot.database.fetchone(
            "SELECT bio FROM fun_profile WHERE user_id = ?",
            (ctx.author.id,),
        )
        if not profile:
            await ctx.warn("You don't have a family profile yet!")
            return

        await ctx.show(card(f"## Family Profile\n{profile['bio']}"))

    @family.command(name="tree")
    @in_guild
    async def family_tree(
        self, ctx: ElinaContext, member: rum.Member = None
    ) -> None:
        """View family tree"""
        member = member or ctx.author
        await ensure_schema(self.bot)

        records = await self.bot.database.fetchall(
            """
            SELECT related_id, relationship FROM fun_family
            WHERE user_id = ?
            """,
            (member.id,),
        )
        spouses = await self.bot.database.fetchall(
            """
            SELECT partner_id FROM fun_marriage
            WHERE user_id = ? AND active = 1
            """,
            (member.id,),
        )

        parents = [
            record["related_id"]
            for record in records
            if record["relationship"] == "parent"
        ]
        children = [
            record["related_id"]
            for record in records
            if record["relationship"] == "child"
        ]

        siblings: list[int] = []
        for parent_id in parents:
            rows = await self.bot.database.fetchall(
                """
                SELECT related_id FROM fun_family
                WHERE user_id = ? AND relationship = 'child'
                """,
                (parent_id,),
            )
            for row in rows:
                sibling = row["related_id"]
                if sibling != member.id and sibling not in siblings:
                    siblings.append(sibling)

        lines = [f"## {member.display_name}'s Family Tree"]
        if spouses:
            lines.append(
                "**Spouses**: "
                + ", ".join(f"<@{row['partner_id']}>" for row in spouses)
            )
        if parents:
            lines.append(
                "**Parents**: " + ", ".join(f"<@{item}>" for item in parents)
            )
        if children:
            lines.append(
                "**Children**: " + ", ".join(f"<@{item}>" for item in children)
            )
        if siblings:
            lines.append(
                "**Siblings**: " + ", ".join(f"<@{item}>" for item in siblings)
            )
        if len(lines) == 1:
            lines.append("No family members yet.")

        await ctx.show(card("\n".join(lines)))


class Counting(commands.Cog):
    """Count together in a channel."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.group(name="counting", invoke_without_command=True)
    @in_guild
    async def counting(self, ctx: ElinaContext) -> None:
        """View current counting configuration"""
        await ensure_schema(self.bot)
        record = await self.bot.database.fetchone(
            """
            SELECT channel_id, current_count, high_score, safe_mode, allow_fails,
                   success_emoji, fail_emoji
            FROM fun_counting
            WHERE guild_id = ?
            """,
            (ctx.guild.id,),
        )
        if record is None:
            await ctx.warn("Counting is not set up in this server!")
            return

        channel = ctx.guild.get_channel(record["channel_id"])
        await ctx.show(
            card(
                f"## Counting\n"
                f"**Channel**: {channel.mention if channel else '`deleted`'}\n"
                f"**Current**: {record['current_count']:,}\n"
                f"**High Score**: {record['high_score']:,}\n"
                f"**Safe Mode**: {'Enabled' if record['safe_mode'] else 'Disabled'}\n"
                f"**Allow Fails**: {'Enabled' if record['allow_fails'] else 'Disabled'}\n"
                f"**Success Emoji**: {record['success_emoji']}\n"
                f"**Fail Emoji**: {record['fail_emoji']}"
            )
        )

    @counting.command(name="setup", usage="#counting")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def counting_setup(
        self, ctx: ElinaContext, channel: rum.TextChannel
    ) -> None:
        """Set up the counting channel"""
        await ensure_schema(self.bot)
        await self.bot.database.execute(
            """
            INSERT INTO fun_counting (guild_id, channel_id) VALUES (?, ?)
            ON CONFLICT (guild_id) DO UPDATE SET channel_id = excluded.channel_id
            """,
            (ctx.guild.id, channel.id),
        )
        await ctx.approve(f"Set {channel.mention} as the counting channel")

    @counting.command(name="remove")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def counting_remove(self, ctx: ElinaContext) -> None:
        """Remove the counting channel"""
        await ensure_schema(self.bot)
        record = await self.bot.database.fetchone(
            "SELECT channel_id FROM fun_counting WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if record is None:
            await ctx.warn("Counting is not set up in this server!")
            return

        await self.bot.database.execute(
            "DELETE FROM fun_counting WHERE guild_id = ?", (ctx.guild.id,)
        )
        await ctx.approve("Removed counting configuration")

    @counting.command(name="reset")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def counting_reset(self, ctx: ElinaContext) -> None:
        """Reset the count to 0"""
        await ensure_schema(self.bot)
        record = await self.bot.database.fetchone(
            "SELECT channel_id FROM fun_counting WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if record is None:
            await ctx.warn("Counting is not set up in this server!")
            return

        await self.bot.database.execute(
            """
            UPDATE fun_counting
            SET current_count = 0, last_user_id = NULL
            WHERE guild_id = ?
            """,
            (ctx.guild.id,),
        )
        await ctx.approve("Reset count to 0")

    @counting.command(name="safemode", usage="true")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def counting_safemode(self, ctx: ElinaContext, enabled: bool) -> None:
        """Toggle safe mode (only allows pure numbers)"""
        await ensure_schema(self.bot)
        await self.bot.database.execute(
            "UPDATE fun_counting SET safe_mode = ? WHERE guild_id = ?",
            (int(enabled), ctx.guild.id),
        )
        await ctx.approve(f"Safe mode {'enabled' if enabled else 'disabled'}")

    @counting.command(name="allowfails", usage="true")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def counting_allowfails(self, ctx: ElinaContext, enabled: bool) -> None:
        """Toggle whether counting can continue after wrong numbers"""
        await ensure_schema(self.bot)
        await self.bot.database.execute(
            "UPDATE fun_counting SET allow_fails = ? WHERE guild_id = ?",
            (int(enabled), ctx.guild.id),
        )
        await ctx.approve(
            f"Allow fails {'enabled' if enabled else 'disabled'}"
        )

    @counting.command(name="highscore")
    @in_guild
    async def counting_highscore(self, ctx: ElinaContext) -> None:
        """View the server's highest count"""
        await ensure_schema(self.bot)
        record = await self.bot.database.fetchone(
            "SELECT high_score FROM fun_counting WHERE guild_id = ?",
            (ctx.guild.id,),
        )
        if record is None or not record["high_score"]:
            await ctx.warn("No high score recorded yet!")
            return

        await ctx.approve(f"Server high score: **{record['high_score']:,}**")

    @counting.command(name="setemoji", usage="success 🎯")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def counting_setemoji(
        self, ctx: ElinaContext, kind: str, emoji: str
    ) -> None:
        """Set custom reaction emojis for correct/wrong numbers"""
        kind = kind.lower()
        if kind not in ("success", "fail"):
            await ctx.warn("Type must be either success or fail!")
            return

        if len(emoji) > 2 and not emoji.startswith("<"):
            await ctx.warn("Please provide a valid emoji!")
            return

        column = "success_emoji" if kind == "success" else "fail_emoji"
        await ensure_schema(self.bot)
        await self.bot.database.execute(
            f"UPDATE fun_counting SET {column} = ? WHERE guild_id = ?",
            (emoji, ctx.guild.id),
        )
        await ctx.approve(f"Set {kind} emoji to {emoji}")

    @staticmethod
    async def _react(message: rum.Message, emoji: str) -> None:
        with suppress(rum.HTTPException, rum.Forbidden):
            await message.add_reaction(emoji)

    @staticmethod
    async def _delete(message: rum.Message) -> None:
        with suppress(rum.HTTPException, rum.Forbidden):
            await message.delete()

    @commands.Cog.listener("on_message")
    async def counting_message(self, message: rum.Message) -> None:
        if message.guild is None or message.author.bot:
            return

        record = await self.bot.database.fetchone(
            """
            SELECT channel_id, current_count, high_score, safe_mode,
                   allow_fails, last_user_id, success_emoji, fail_emoji
            FROM fun_counting
            WHERE guild_id = ?
            """,
            (message.guild.id,),
        )
        if record is None or message.channel.id != record["channel_id"]:
            return

        content = message.content.strip()
        if record["safe_mode"]:
            if not content.isdigit():
                await self._delete(message)
                return
            number = int(content)
        else:
            try:
                number = solve_expression(content)
            except Exception:
                await self._delete(message)
                return

        expected = record["current_count"] + 1

        if message.author.id == record["last_user_id"]:
            await self._react(message, record["fail_emoji"])
            if not record["allow_fails"]:
                await self.bot.database.execute(
                    """
                    UPDATE fun_counting
                    SET current_count = 0, last_user_id = NULL
                    WHERE guild_id = ?
                    """,
                    (message.guild.id,),
                )
                await message.reply(
                    "You can't count twice in a row! Count reset to 0."
                )
            return

        if number == expected:
            await self._react(message, record["success_emoji"])
            if number % 50 == 0:
                await self._react(message, "💯")

            high_score = max(number, record["high_score"])
            await self.bot.database.execute(
                """
                UPDATE fun_counting
                SET current_count = ?, high_score = ?, last_user_id = ?
                WHERE guild_id = ?
                """,
                (number, high_score, message.author.id, message.guild.id),
            )
            if number > record["high_score"]:
                await message.reply(f"🎉 New high score: {number:,}!")
        else:
            await self._react(message, record["fail_emoji"])
            if not record["allow_fails"]:
                await self.bot.database.execute(
                    """
                    UPDATE fun_counting
                    SET current_count = 0, last_user_id = NULL
                    WHERE guild_id = ?
                    """,
                    (message.guild.id,),
                )
                await message.reply(
                    f"Wrong number! The next number should have been "
                    f"{expected}. Count reset to 0."
                )


class Chat(commands.Cog):
    """Uwuify or delete members' messages."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _toggle(
        self,
        ctx: ElinaContext,
        table: str,
        label: str,
        member: rum.Member,
    ) -> None:
        await ensure_schema(self.bot)
        record = await self.bot.database.fetchone(
            f"SELECT user_id FROM {table} WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, member.id),
        )
        if record is None:
            await self.bot.database.execute(
                f"INSERT INTO {table} (guild_id, user_id) VALUES (?, ?)",
                (ctx.guild.id, member.id),
            )
            await ctx.approve(f"Added **{member}** to {label}!")
            return

        if not await ctx.yes_no(
            f"Would you like to remove **{member}** from {label}?"
        ):
            return

        await self.bot.database.execute(
            f"DELETE FROM {table} WHERE guild_id = ? AND user_id = ?",
            (ctx.guild.id, member.id),
        )
        await ctx.approve(f"Removed **{member}** from {label}!")

    async def _reset(self, ctx: ElinaContext, table: str, label: str) -> None:
        await ensure_schema(self.bot)
        record = await self.bot.database.fetchone(
            f"SELECT user_id FROM {table} WHERE guild_id = ? LIMIT 1",
            (ctx.guild.id,),
        )
        if record is None:
            await ctx.warn(f"There is no one in {label}!")
            return

        if not await ctx.yes_no(f"Would you like to remove everyone from {label}?"):
            return

        await self.bot.database.execute(
            f"DELETE FROM {table} WHERE guild_id = ?", (ctx.guild.id,)
        )
        await ctx.approve(f"Removed everyone from {label}!")

    @commands.group(name="shutup", invoke_without_command=True)
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def shutup(self, ctx: ElinaContext, *, member: rum.Member) -> None:
        """Automatically delete a person's messages.
        Re-running this command will remove the shutup.
        """
        await self._toggle(ctx, "fun_shutup", "shutup", member)

    @shutup.command(name="reset")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def shutup_reset(self, ctx: ElinaContext) -> None:
        """Remove everyone from shutup."""
        await self._reset(ctx, "fun_shutup", "shutup")

    @commands.group(name="uwulock", invoke_without_command=True)
    @commands.has_permissions(manage_messages=True)
    @in_guild
    async def uwulock(self, ctx: ElinaContext, *, member: rum.Member) -> None:
        """Uwuify a person's messages.
        Re-running this command will remove the uwulock.
        """
        await self._toggle(ctx, "fun_uwulock", "uwulock", member)

    @uwulock.command(name="reset")
    @commands.has_permissions(manage_guild=True)
    @in_guild
    async def uwulock_reset(self, ctx: ElinaContext) -> None:
        """Remove everyone from uwulock."""
        await self._reset(ctx, "fun_uwulock", "uwulock")

    async def _webhook(self, channel: rum.abc.Messageable) -> rum.Webhook | None:
        if not channel.permissions_for(channel.guild.me).manage_webhooks:
            return None

        try:
            for webhook in await channel.webhooks():
                if webhook.user == self.bot.user:
                    return webhook
            return await channel.create_webhook(name="elina")
        except (rum.Forbidden, rum.HTTPException):
            return None

    async def _uwuify(self, message: rum.Message) -> None:
        if not message.content.strip():
            return

        webhook = await self._webhook(message.channel)
        if webhook is None:
            return

        options = {}
        if isinstance(message.channel, rum.Thread):
            options["thread"] = message.channel

        try:
            await webhook.send(
                content=uwuify(message.content),
                username=message.author.display_name,
                avatar_url=message.author.display_avatar.url,
                **options,
            )
        except rum.HTTPException:
            return

        with suppress(rum.HTTPException, rum.Forbidden):
            await message.delete()

    @commands.Cog.listener("on_message")
    async def chat_listener(self, message: rum.Message) -> None:
        if message.guild is None or message.author.bot:
            return

        shutup = await self.bot.database.fetchone(
            "SELECT user_id FROM fun_shutup WHERE guild_id = ? AND user_id = ?",
            (message.guild.id, message.author.id),
        )
        uwulock = await self.bot.database.fetchone(
            "SELECT user_id FROM fun_uwulock WHERE guild_id = ? AND user_id = ?",
            (message.guild.id, message.author.id),
        )
        if shutup is None and uwulock is None:
            return

        if uwulock is not None:
            await self._uwuify(message)
        if shutup is not None:
            with suppress(rum.HTTPException, rum.Forbidden):
                await message.delete()


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Fun(bot))
    bot.add_cog(Games(bot))
    bot.add_cog(Family(bot))
    bot.add_cog(Counting(bot))
    bot.add_cog(Chat(bot))
