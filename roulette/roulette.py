import asyncio
import logging
import random
import re
from dataclasses import dataclass
from typing import FrozenSet, List, Optional

import discord
from redbot.core import app_commands, bank, commands
from redbot.core.bot import Red
from redbot.core.errors import BalanceTooHigh
from redbot.core.utils.chat_formatting import humanize_number

log = logging.getLogger("red.roulette")

NO_MENTIONS = discord.AllowedMentions.none()
RNG = random.SystemRandom()

# Single-zero (European) wheel
RED_NUMBERS = frozenset({1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36})
BLACK_NUMBERS = frozenset(set(range(1, 37)) - RED_NUMBERS)
HISTORY_SIZE = 10


class BetError(ValueError):
    """Raised when a bet string can't be understood or isn't a legal bet"""


@dataclass(frozen=True)
class Bet:
    kind: str  # "inside" or "outside"
    label: str
    numbers: FrozenSet[int]
    payout: int  # paid at payout:1

    def wins(self, number: int) -> bool:
        return number in self.numbers


def colour_of(number: int) -> str:
    if number == 0:
        return "green"
    return "red" if number in RED_NUMBERS else "black"


def emoji_of(number: int) -> str:
    return {"green": "🟢", "red": "🔴", "black": "⚫"}[colour_of(number)]


def describe_number(number: int) -> str:
    """Which outside bets a number hits, e.g. 'Red · Odd · Low · 1st dozen · Column 2'"""
    if number == 0:
        return "Green · Zero (all outside bets lose)"
    parts = [
        colour_of(number).title(),
        "Even" if number % 2 == 0 else "Odd",
        "Low" if number <= 18 else "High",
        ("1st", "2nd", "3rd")[(number - 1) // 12] + " dozen",
        f"Column {(number - 1) % 3 + 1}",
    ]
    return " · ".join(parts)


# ---------------------------------------------------------------------------
# Bet parsing
# ---------------------------------------------------------------------------

OUTSIDE_BETS = {
    "red": Bet("outside", "Red", RED_NUMBERS, 1),
    "black": Bet("outside", "Black", BLACK_NUMBERS, 1),
    "odd": Bet("outside", "Odd", frozenset(range(1, 37, 2)), 1),
    "even": Bet("outside", "Even", frozenset(range(2, 37, 2)), 1),
    "low": Bet("outside", "Low (1–18)", frozenset(range(1, 19)), 1),
    "high": Bet("outside", "High (19–36)", frozenset(range(19, 37)), 1),
}
OUTSIDE_ALIASES = {
    "r": "red",
    "b": "black",
    "1-18": "low",
    "1to18": "low",
    "manque": "low",
    "19-36": "high",
    "19to36": "high",
    "passe": "high",
}
ORDINALS = {"1": 1, "1st": 1, "first": 1, "2": 2, "2nd": 2, "second": 2, "3": 3, "3rd": 3, "third": 3}
FIRST_FOUR = Bet("inside", "First Four (0–3)", frozenset({0, 1, 2, 3}), 8)


def _dozen(n: int) -> Bet:
    start = (n - 1) * 12 + 1
    return Bet("outside", f"{('1st', '2nd', '3rd')[n - 1]} dozen ({start}–{start + 11})", frozenset(range(start, start + 12)), 2)


def _column(n: int) -> Bet:
    return Bet("outside", f"Column {n}", frozenset(range(n, 37, 3)), 2)


def _number(token: str) -> int:
    if not token.isdigit() or not 0 <= int(token) <= 36:
        raise BetError(f"`{token}` isn't a number on the wheel (0–36).")
    return int(token)


def _row_start(n: int) -> int:
    """First number of the street (row of three) containing n"""
    return (n - 1) // 3 * 3 + 1


def _adjacent(a: int, b: int) -> bool:
    a, b = sorted((a, b))
    if a == 0:
        return b in (1, 2, 3)
    if b - a == 3:
        return True
    return b - a == 1 and a % 3 != 0  # side by side in the same row


def _corner(top_left: int) -> FrozenSet[int]:
    if top_left < 1 or top_left % 3 == 0 or top_left > 32:
        raise BetError(
            f"`{top_left}` can't start a corner. Use the lowest number of a 2×2 block, e.g. `corner 1` = 1/2/4/5."
        )
    return frozenset({top_left, top_left + 1, top_left + 3, top_left + 4})


def parse_bet(text: str) -> Bet:
    s = " ".join(text.lower().split())
    if not s:
        raise BetError("You need to say what you're betting on.")

    s = OUTSIDE_ALIASES.get(s, s)
    if s in OUTSIDE_BETS:
        return OUTSIDE_BETS[s]
    if s in ("firstfour", "first four", "basket", "topline", "top line"):
        return FIRST_FOUR

    # 1st12 / 2nd12 / 3rd12
    m = re.fullmatch(r"(1st|2nd|3rd)\s*12", s)
    if m:
        return _dozen(ORDINALS[m.group(1)])

    tokens = [t for t in re.split(r"[\s,/\-]+", s) if t]
    head, args = tokens[0], tokens[1:]

    # Bare numbers: one = straight up, two = split, four = corner
    if head.isdigit():
        args, head = tokens, {1: "straight", 2: "split", 4: "corner"}.get(len(tokens), "split")

    if head in ("dozen", "doz", "d"):
        if len(args) != 1 or args[0] not in ORDINALS:
            raise BetError("Dozen bets look like `dozen 1`, `dozen 2` or `dozen 3`.")
        return _dozen(ORDINALS[args[0]])

    if head in ("column", "col", "c"):
        if len(args) != 1 or args[0] not in ORDINALS:
            raise BetError("Column bets look like `column 1`, `column 2` or `column 3`.")
        return _column(ORDINALS[args[0]])

    if head in ("straight", "single", "number"):
        if len(args) != 1:
            raise BetError("Straight bets take one number, e.g. `17` or `straight 17`.")
        n = _number(args[0])
        return Bet("inside", f"Straight {n}", frozenset({n}), 35)

    if head == "split":
        if len(args) != 2:
            raise BetError("Split bets take two neighbouring numbers, e.g. `split 17 18`.")
        a, b = sorted(_number(t) for t in args)
        if not _adjacent(a, b):
            raise BetError(f"{a} and {b} aren't next to each other on the table, so you can't split them.")
        return Bet("inside", f"Split {a}/{b}", frozenset({a, b}), 17)

    if head in ("street", "row", "trio"):
        if len(args) != 1:
            raise BetError("Street bets take any number in the row, e.g. `street 13` = 13/14/15.")
        n = _number(args[0])
        if n == 0:
            raise BetError("0 isn't part of a street. Try `firstfour` for 0/1/2/3.")
        start = _row_start(n)
        return Bet("inside", f"Street {start}–{start + 2}", frozenset(range(start, start + 3)), 11)

    if head in ("corner", "square", "quad"):
        if len(args) == 1:
            nums = _corner(_number(args[0]))
        elif len(args) == 4:
            given = sorted(_number(t) for t in args)
            nums = _corner(given[0])
            if set(given) != nums:
                raise BetError(f"{'/'.join(map(str, given))} isn't a 2×2 block on the table.")
        else:
            raise BetError("Corner bets look like `corner 1` or `corner 1 2 4 5`.")
        return Bet("inside", f"Corner {'/'.join(map(str, sorted(nums)))}", nums, 8)

    if head in ("sixline", "six", "line", "doublestreet"):
        if len(args) != 1:
            raise BetError("Six line bets take a number in the first of two rows, e.g. `sixline 1` = 1–6.")
        n = _number(args[0])
        if n == 0:
            raise BetError("0 isn't part of a six line.")
        start = _row_start(n)
        if start > 31:
            raise BetError("The bottom row (34–36) can't start a six line. Use `sixline 31` for 31–36.")
        return Bet("inside", f"Six Line {start}–{start + 5}", frozenset(range(start, start + 6)), 5)

    raise BetError(f"I don't know the bet `{text}`. See `roulettebets` for the list.")


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------

BOARD = "\n".join(
    ["      0"] + [" ".join(f"{n:>2}" for n in range(r, r + 3)) for r in range(1, 37, 3)]
)

BETS_HELP_INSIDE = (
    "**Inside bets**\n"
    "`17` / `straight 17` — one number · **35:1**\n"
    "`split 17 18` — two neighbours · **17:1**\n"
    "`street 13` — a row of three (13–15) · **11:1**\n"
    "`corner 1` / `corner 1 2 4 5` — a 2×2 block · **8:1**\n"
    "`firstfour` — 0, 1, 2, 3 · **8:1**\n"
    "`sixline 1` — two rows (1–6) · **5:1**"
)
BETS_HELP_OUTSIDE = (
    "**Outside bets** (lose on 0)\n"
    "`red` · `black` · `odd` · `even` · `low` (1–18) · `high` (19–36) · **1:1**\n"
    "`dozen 1|2|3` / `1st12` — 1–12, 13–24, 25–36 · **2:1**\n"
    "`column 1|2|3` — a column of the table · **2:1**"
)


def bets_help_view() -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            discord.ui.TextDisplay("## 🎡 Roulette Bets\n-# Single-zero wheel · `roulette <amount> <bet>`"),
            discord.ui.Separator(),
            discord.ui.TextDisplay(BETS_HELP_INSIDE),
            discord.ui.TextDisplay(BETS_HELP_OUTSIDE),
            discord.ui.Separator(),
            discord.ui.TextDisplay(f"**Table**\n```\n{BOARD}\n```\n-# Columns run top to bottom: column 1 is 1, 4, 7 … 34."),
            accent_colour=discord.Colour.dark_green(),
        )
    )
    return view


@dataclass
class Spin:
    number: int
    stake: int
    returned: int  # credits paid back (0 on a loss, stake + winnings on a win)
    balance: int

    @property
    def won(self) -> bool:
        return self.returned > 0


class SpinAgainButton(discord.ui.Button):
    def __init__(self, layout: "RouletteView", disabled: bool):
        super().__init__(label="Spin Again", emoji="🎡", style=discord.ButtonStyle.success, disabled=disabled)
        self.layout = layout

    async def callback(self, interaction: discord.Interaction):
        await self.layout.spin_again(interaction)


class RouletteView(discord.ui.LayoutView):
    """Components v2 result card for a roulette spin, with a Spin Again button"""

    def __init__(self, cog: "Roulette", user: discord.abc.User, bet: Bet, amount: int, currency: str):
        super().__init__(timeout=120)
        self.cog = cog
        self.user = user
        self.bet = bet
        self.amount = amount
        self.currency = currency
        self.history: List[int] = []
        self.session_net = 0
        self.spins = 0
        self.message: Optional[discord.Message] = None
        self.lock = asyncio.Lock()

    def record(self, spin: Spin) -> None:
        self.history.insert(0, spin.number)
        del self.history[HISTORY_SIZE:]
        self.session_net += spin.returned - spin.stake
        self.spins += 1
        self.build(spin)

    def build(self, spin: Spin, note: Optional[str] = None, disabled: bool = False) -> None:
        header = f"## 🎡 Roulette\n# {emoji_of(spin.number)} {spin.number}\n-# {describe_number(spin.number)}"

        bet_line = (
            f"**Bet:** {self.bet.label} · {humanize_number(self.amount)} {self.currency} "
            f"· pays {self.bet.payout}:1 · {self.bet.kind}"
        )
        if spin.won:
            outcome = f"✅ **Won +{humanize_number(spin.returned - spin.stake)}** {self.currency}"
        else:
            outcome = f"❌ **Lost {humanize_number(spin.stake)}** {self.currency}"

        footer = [f"-# {self.user.mention} · Balance: {humanize_number(spin.balance)} {self.currency}"]
        if self.spins > 1:
            sign = "+" if self.session_net > 0 else "-" if self.session_net < 0 else "±"
            footer.append(
                f"-# Session: {self.spins} spins · {sign}{humanize_number(abs(self.session_net))} {self.currency}"
            )
            footer.append("-# Recent: " + " ".join(f"{emoji_of(n)}{n}" for n in self.history))
        if note:
            footer.append(f"-# ⚠️ {note}")

        row = discord.ui.ActionRow()
        row.add_item(SpinAgainButton(self, disabled))

        self.clear_items()
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(header),
                discord.ui.Separator(),
                discord.ui.TextDisplay(f"{bet_line}\n{outcome}"),
                discord.ui.TextDisplay("\n".join(footer)),
                discord.ui.Separator(),
                row,
                accent_colour=discord.Colour.green() if spin.won else discord.Colour.red(),
            )
        )
        self.last_spin = spin

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message(
                "This isn't your table. Place your own bet with `/roulette`.", ephemeral=True
            )
            return False
        return True

    async def spin_again(self, interaction: discord.Interaction) -> None:
        async with self.lock:
            try:
                spin = await self.cog.play(self.user, self.bet, self.amount)
            except ValueError as e:
                self.build(self.last_spin, note=str(e))
                await interaction.response.edit_message(view=self, allowed_mentions=NO_MENTIONS)
                return
            self.record(spin)
            await interaction.response.edit_message(view=self, allowed_mentions=NO_MENTIONS)

    async def on_timeout(self):
        if not self.message:
            return
        self.build(self.last_spin, disabled=True)
        try:
            await self.message.edit(view=self, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            pass


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------

AUTOCOMPLETE_HINTS = [
    "red", "black", "odd", "even", "low", "high",
    "dozen 1", "dozen 2", "dozen 3", "column 1", "column 2", "column 3",
    "firstfour", "straight 17", "split 17 18", "street 13", "corner 1", "sixline 1",
]


class Roulette(commands.Cog):
    """Single-zero roulette with inside and outside bets."""

    def __init__(self, bot: Red):
        self.bot = bot

    async def red_delete_data_for_user(self, **kwargs):
        """Nothing to delete."""
        return

    async def play(self, user: discord.abc.User, bet: Bet, amount: int) -> Spin:
        """Take the stake, spin, pay out. Raises ValueError if the user can't cover the bet."""
        currency = await bank.get_currency_name(getattr(user, "guild", None))
        if not await bank.can_spend(user, amount):
            balance = await bank.get_balance(user)
            raise ValueError(
                f"You need {humanize_number(amount)} {currency} but only have {humanize_number(balance)}."
            )
        await bank.withdraw_credits(user, amount)

        number = RNG.randint(0, 36)
        returned = amount * (bet.payout + 1) if bet.wins(number) else 0
        if returned:
            try:
                await bank.deposit_credits(user, returned)
            except BalanceTooHigh as e:
                await bank.set_balance(user, e.max_balance)

        return Spin(number=number, stake=amount, returned=returned, balance=await bank.get_balance(user))

    @commands.hybrid_command(name="roulette")
    @commands.guild_only()
    @app_commands.describe(
        amount="Credits to bet",
        bet="e.g. red, 17, split 17 18, street 13, corner 1, sixline 1, dozen 2, column 3",
    )
    async def roulette(self, ctx: commands.Context, amount: int, *, bet: str):
        """Spin the roulette wheel.

        Inside bets: `17`, `split 17 18`, `street 13`, `corner 1`, `firstfour`, `sixline 1`
        Outside bets: `red`/`black`, `odd`/`even`, `low`/`high`, `dozen 1-3`, `column 1-3`

        See `[p]roulettebets` for payouts and the table layout.
        """
        if amount < 1:
            await ctx.send("You have to bet at least 1.", ephemeral=True)
            return
        try:
            parsed = parse_bet(bet)
        except BetError as e:
            await ctx.send(str(e), ephemeral=True)
            return

        try:
            spin = await self.play(ctx.author, parsed, amount)
        except ValueError as e:
            await ctx.send(str(e), ephemeral=True)
            return

        currency = await bank.get_currency_name(ctx.guild)
        view = RouletteView(self, ctx.author, parsed, amount, currency)
        view.record(spin)
        view.message = await ctx.send(view=view, allowed_mentions=NO_MENTIONS)

    @roulette.autocomplete("bet")
    async def bet_autocomplete(self, interaction: discord.Interaction, current: str):
        current = current.lower().strip()
        if not current:
            choices = AUTOCOMPLETE_HINTS
        else:
            choices = [h for h in AUTOCOMPLETE_HINTS if h.startswith(current)] or [current]
        return [app_commands.Choice(name=c, value=c) for c in choices[:25]]

    @commands.hybrid_command(name="roulettebets")
    async def roulettebets(self, ctx: commands.Context):
        """Show every roulette bet type, its payout and the table layout."""
        await ctx.send(view=bets_help_view(), allowed_mentions=NO_MENTIONS)
