# -*- coding: utf-8 -*-
import asyncio
import difflib
import logging
import random
from string import ascii_letters, digits
from typing import List, Optional, Union

import discord
from redbot.core import commands
from redbot.core.i18n import Translator
from redbot.core.utils.chat_formatting import bold, box, humanize_number, pagify

from .abc import AdventureMixin
from .bank import bank
from .cart import Trader
from .charsheet import Character, Item
from .constants import DEV_LIST, Rarities, Slot
from .converters import RarityConverter, SlotConverter
from .helpers import escape, is_dev
from .menus import BaseMenu, SimpleSource
from .rng import GameSeed, Random

_ = Translator("Adventure", __file__)

log = logging.getLogger("red.cogs.adventure")


class DevCommands(AdventureMixin):
    """This class will handle dealing with developer only commands"""

    async def no_dev_prompt(self, ctx: commands.Context) -> bool:
        if ctx.author.id in DEV_LIST:
            return True
        confirm_token = "".join(random.choices((*ascii_letters, *digits), k=16))
        await ctx.send(
            "**__You should not be running this command.__** "
            "Any issues that arise from you running this command will not be supported. "
            "If you wish to continue, enter this token as your next message."
            f"\n\n{confirm_token}"
        )
        try:
            message = await ctx.bot.wait_for(
                "message",
                check=lambda m: m.channel.id == ctx.channel.id and m.author.id == ctx.author.id,
                timeout=60,
            )
        except asyncio.TimeoutError:
            await ctx.send(_("Did not get confirmation, cancelling."))
            return False
        else:
            if message.content.strip() == confirm_token:
                return True
            else:
                await ctx.send(_("Did not get a matching confirmation, cancelling."))
                return False

    @commands.command(name="devcooldown")
    @commands.bot_has_permissions(add_reactions=True)
    @commands.is_owner()
    async def _devcooldown(self, ctx: commands.Context):
        """[Dev] Resets the after-adventure cooldown in this server."""
        if not await self.no_dev_prompt(ctx):
            return
        await self.config.guild(ctx.guild).cooldown.set(0)
        await ctx.tick()

    @commands.command()
    @commands.bot_has_permissions(add_reactions=True)
    @commands.is_owner()
    async def makecart(self, ctx: commands.Context, stockcount: Optional[int] = None):
        """[Dev] Force a cart to appear."""
        if not await self.no_dev_prompt(ctx):
            return
        trader = Trader(60, ctx, self)
        await trader.start(ctx, bypass=True, stockcount=stockcount)
        await asyncio.sleep(60)
        trader.stop()
        await trader.on_timeout()

    @commands.command()
    @commands.is_owner()
    async def genitems(
        self,
        ctx: commands.Context,
        member: Optional[discord.Member],
        rarity: RarityConverter,
        slot: Optional[SlotConverter] = None,
        num: int = 1,
    ):
        """[Dev] Generate random items.

        Optionally mention a member first to generate items for them instead of yourself.
        Leave out the slot to get a random slot for each item.
        """
        if not await self.no_dev_prompt(ctx):
            return
        user = member or ctx.author
        async with self.get_lock(user):
            try:
                c = await Character.from_json(ctx, self.config, user, self._daily_bonus)
            except Exception as exc:
                log.exception("Error with the new character sheet", exc_info=exc)
                return
            for _loop_counter in range(num):
                await c.add_to_backpack(await self._genitem(ctx, rarity, slot))
            await self.config.user(user).set(await c.to_json(ctx, self.config))
        if user == ctx.author:
            await ctx.invoke(self._backpack)
        else:
            await ctx.send(f"Generated {num} {rarity.get_name()} {slot or 'random slot'} item(s) for {user.display_name}.")

    @commands.command()
    @commands.bot_has_permissions(add_reactions=True)
    @commands.is_owner()
    async def copyuser(self, ctx: commands.Context, user_id: int):
        """[Owner] Copy another members data to yourself.

        Note this overrides your current data.
        """
        user_data = await self.config.user_from_id(user_id).all()
        await self.config.user(ctx.author).set(user_data)
        await ctx.tick()

    @commands.command()
    @commands.bot_has_permissions(add_reactions=True)
    @commands.is_owner()
    async def devrebirth(
        self,
        ctx: commands.Context,
        rebirth_level: int = 1,
        character_level: int = 1,
        users: commands.Greedy[discord.Member] = None,
    ):
        """[Dev] Set multiple users rebirths and level."""
        if not await self.no_dev_prompt(ctx):
            return
        targets = users or [ctx.author]
        if not is_dev(ctx.author):
            if rebirth_level > 100:
                await ctx.send("Rebirth is too high.")
                await ctx.send_help()
                return
            elif character_level > 1000:
                await ctx.send("Level is too high.")
                await ctx.send_help()
                return
        for target in targets:
            async with self.get_lock(target):
                try:
                    c = await Character.from_json(ctx, self.config, target, self._daily_bonus)
                except Exception as exc:
                    log.exception("Error with the new character sheet", exc_info=exc)
                    continue
                bal = await bank.get_balance(target)
                if bal >= 1000:
                    withdraw = bal - 1000
                    await bank.withdraw_credits(target, withdraw)
                else:
                    withdraw = bal
                    await bank.set_balance(target, 0)
                character_data = await c.rebirth(dev_val=rebirth_level)
                await self.config.user(target).set(character_data)
                await ctx.send(
                    content=box(
                        _("{c}, congratulations on your rebirth.\nYou paid {bal}.").format(
                            c=escape(target.display_name), bal=humanize_number(withdraw)
                        ),
                        lang="ansi",
                    )
                )
            await self._add_rewards(ctx, target, int((character_level) ** 3.5) + 1, 0, False)
        await ctx.tick()

    @commands.command()
    @commands.bot_has_permissions(add_reactions=True)
    @commands.is_owner()
    async def devreset(self, ctx: commands.Context, users: commands.Greedy[Union[discord.Member, discord.User]]):
        """[Dev] Reset the skill cooldown for multiple users."""
        if not await self.no_dev_prompt(ctx):
            return
        targets = users or [ctx.author]
        for target in targets:
            async with self.get_lock(target):
                try:
                    c = await Character.from_json(ctx, self.config, target, self._daily_bonus)
                except Exception as exc:
                    log.exception("Error with the new character sheet", exc_info=exc)
                    continue
                c.heroclass["ability"] = False
                c.heroclass["cooldown"] = 0
                if "catch_cooldown" in c.heroclass:
                    c.heroclass["catch_cooldown"] = 0
                await self.config.user(target).set(await c.to_json(ctx, self.config))
        await ctx.tick()

    @commands.command(name="adventureseed")
    @commands.bot_has_permissions(add_reactions=True, embed_links=True)
    @commands.is_owner()
    async def _adventureseed(self, ctx: commands.Context, seed: Union[str, int]):
        """[Owner] Shows information about an adventure seed"""
        if isinstance(seed, str):
            seed = int(seed, 16)
        gameseed = GameSeed.from_int(int(seed))
        rng = Random(gameseed)
        c = await Character.from_json(ctx, self.config, ctx.author, self._daily_bonus)
        monster_roster, monster_stats, transcended = await self.update_monster_roster(c=c, rng=rng)
        challenge = await self.get_challenge(monster_roster, rng)
        attribute = rng.choice(list(self.ATTRIBS.keys()))
        monster = monster_roster[challenge].copy()
        seed_box = box(hex(rng.internal_seed)[2:].upper())

        hp = monster["hp"]
        dipl = monster["dipl"]
        pdef = monster["pdef"]
        mdef = monster["mdef"]
        cdef = monster.get("cdef", 1.0)
        boss = monster["boss"]
        miniboss = monster["miniboss"]
        base_stats = f"HP: {hp}\nCHA: {dipl}\nPDEF: {pdef:0.2f}\nMDEF: {mdef:0.2f}\nCDEF: {cdef:0.2f}"

        dynamic_stats = self._dynamic_monster_stats(monster.copy(), rng)
        state = rng.getstate()
        easy_mode = bool(rng.getrandbits(1))
        no_monster_30 = rng.randint(0, 100) == 25
        rng.setstate(state)
        no_monster = rng.randint(0, 100) == 25

        dhp = dynamic_stats["hp"]
        ddipl = dynamic_stats["dipl"]
        dpdef = dynamic_stats["pdef"]
        dmdef = dynamic_stats["mdef"]
        dcdef = dynamic_stats.get("cdef", 1.0)
        d_stats = f"HP: {dhp}\nCHA: {ddipl}\nPDEF: {dpdef:0.2f}\nMDEF: {dmdef:0.2f}\nCDEF: {dcdef:0.2f}"

        attribute_stats = self.ATTRIBS[attribute]
        true_hp = max(int(dhp * attribute_stats[0] * monster_stats), 1)
        true_dipl = max(int(ddipl * attribute_stats[1] * monster_stats), 1)
        embed = discord.Embed(
            title=f"a{attribute} {challenge}",
            description=(
                f"HP: **{true_hp}**\nCHA: **{true_dipl}**"
                f"\nHP Mod: **{attribute_stats[0]}**\nCHA Mod: **{attribute_stats[1]}**"
            ),
        )
        embed.add_field(name="Base Stats", value=base_stats)
        embed.add_field(name="Dynamic Stats", value=d_stats)

        embed.add_field(name="Seed Stats", value=f"{str(gameseed.stat_range)}")
        embed.add_field(name="Seed", value=seed_box)
        embed.add_field(
            name="Easy Mode under 30 rebirths",
            value=str(easy_mode),
        )
        if no_monster:
            embed.add_field(name="No Monster", value=str(no_monster))
        if no_monster_30:
            embed.add_field(name="No Monster under 30 rebirths", value=str(no_monster_30))
        if boss:
            embed.add_field(name="Boss", value=str(boss))
        if miniboss:
            requirements = ", ".join(i for i in miniboss.get("requirements", []))
            embed.add_field(name="Miniboss", value=f"{requirements}")
        if transcended:
            embed.add_field(name="Transcended", value=str(transcended))
        if monster.get("image", None):
            embed.set_image(url=monster["image"])
        await ctx.send(embed=embed)

    @commands.command(name="adventurestats")
    @commands.bot_has_permissions(add_reactions=True, embed_links=True)
    @commands.is_owner()
    async def _adventurestats(self, ctx: commands.Context, guild: Optional[discord.Guild] = None):
        """[Owner] Show all current adventures."""
        msg = bold(_("Active Adventures\n"))
        embed_list = []
        if guild is None:
            guild: discord.Guild = ctx.guild
        if guild is None:
            return await ctx.send_help()
        if len(self._sessions) > 0:
            for server_id, adventure in self._sessions.items():
                server = self.bot.get_guild(server_id)
                if server is None:
                    # should not happen but the type checker is happier
                    continue
                pdef = adventure.monster_modified_stats["pdef"]
                mdef = adventure.monster_modified_stats["mdef"]
                cdef = adventure.monster_modified_stats.get("cdef", 1.0)
                hp = adventure.monster_hp()
                dipl = adventure.monster_dipl()
                seed = hex(adventure.rng.internal_seed)[2:].upper()
                msg += (
                    f"{server.name} - "
                    f"[{adventure.challenge}]({adventure.message.jump_url})\n"
                    f"(hp:**{hp}**-char:**{dipl}**-pdef:**{pdef:0.2f}**-mdef:**{mdef:0.2f}**-cdef:**{cdef:0.2f}**)\n"
                    f"{box(seed)}\n\n"
                )
        else:
            msg += "None.\n\n"
        stats = self._adv_results.get_stat_range(guild)
        stats_msg = _("Stats for {guild_name}\n{stats}").format(guild_name=guild.name, stats=str(stats))
        for page in pagify(msg, delims=["\n\n"], page_length=2048):
            embed = discord.Embed(description=page)
            embed.add_field(name=_("Guild Stats"), value=stats_msg)
            embed_list.append(embed)
        await BaseMenu(
            source=SimpleSource(embed_list),
            delete_message_after=True,
            clear_reactions_after=True,
            timeout=60,
        ).start(ctx=ctx)

    @staticmethod
    def _fuzzy_find(query: str, names: List[str]) -> List[str]:
        """Find names matching `query`: exact, then substring, then close spelling.

        Case and apostrophes are ignored, so "santas coat" finds "Santa'S Red Velvet Coat".
        Returns one name for a clear match, several for an ambiguous one, or none.
        """

        def norm(text: str) -> str:
            return " ".join(text.lower().replace("'", "").replace("\N{RIGHT SINGLE QUOTATION MARK}", "").split())

        # Typed exactly (ignoring case): lets you pick "Santa'S Coat" over "Santas Coat" when both exist.
        raw = [name for name in names if name.lower() == query.strip().lower()]
        if raw:
            return raw[:1]
        q = norm(query)
        normed = {name: norm(name) for name in names}
        exact = [name for name, n in normed.items() if n == q]
        if exact:
            return exact[:1]
        words = q.split()
        contains = [name for name, n in normed.items() if all(w in n for w in words)]
        if contains:
            return sorted(contains)
        close = difflib.get_close_matches(q, list(normed.values()), n=5, cutoff=0.5)
        return [name for name, n in normed.items() if n in close]

    async def _send_matches(self, ctx: commands.Context, query: str, matches: List[str]) -> bool:
        """Tell the user when `query` matched nothing or too much. Returns True when there's one match."""
        if len(matches) == 1:
            return True
        if not matches:
            await ctx.send(_("No set piece matches `{query}`.").format(query=query))
        else:
            listing = "\n".join(f"- {m}" for m in matches[:15])
            more = _("\n…and {n} more.").format(n=len(matches) - 15) if len(matches) > 15 else ""
            await ctx.send(
                _("`{query}` matches several pieces, so be more specific:\n{listing}{more}").format(
                    query=query, listing=listing, more=more
                )
            )
        return False

    @commands.group(name="devsetpiece")
    @commands.is_owner()
    async def devsetpiece(self, ctx: commands.Context):
        """[Dev] Give or take specific set pieces.

        Piece names are matched loosely: any part of the name works, case and apostrophes are ignored.
        """

    @devsetpiece.command(name="add")
    async def devsetpiece_add(
        self, ctx: commands.Context, member: discord.Member, amount: Optional[int] = 1, *, piece: str
    ):
        """[Dev] Give a member a set piece from this theme's tr_set.json.

        Example: `[p]devsetpiece add @member santas coat`
        """
        if amount < 1:
            return await ctx.send(_("Amount has to be at least 1."))
        if not await self.no_dev_prompt(ctx):
            return
        matches = self._fuzzy_find(piece, list(self.TR_GEAR_SET.keys()))
        if not await self._send_matches(ctx, piece, matches):
            return
        name = matches[0]
        async with self.get_lock(member):
            try:
                c = await Character.from_json(ctx, self.config, member, self._daily_bonus)
            except Exception as exc:
                log.exception("Error with the new character sheet", exc_info=exc)
                return
            item = Item.from_json(ctx, {name: self.TR_GEAR_SET[name]})
            item.owned = amount
            await c.add_to_backpack(item, number=amount)
            await self.config.user(member).set(await c.to_json(ctx, self.config))
        await ctx.send(
            _("Gave {amount}x **{item}** (set `{set}`) to {member}.").format(
                amount=amount, item=item.name, set=item.set, member=escape(member.display_name)
            )
        )

    @devsetpiece.command(name="remove")
    async def devsetpiece_remove(
        self, ctx: commands.Context, member: discord.Member, amount: Optional[int] = 1, *, piece: str
    ):
        """[Dev] Take a set piece from a member, from their backpack first, then their equipped gear.

        This searches the member's own items, so it also finds old pieces whose names no longer
        match tr_set.json (like "Santa'S Red Velvet Coat").

        Example: `[p]devsetpiece remove @member 2 santas coat`
        """
        if amount < 1:
            return await ctx.send(_("Amount has to be at least 1."))
        if not await self.no_dev_prompt(ctx):
            return
        async with self.get_lock(member):
            try:
                c = await Character.from_json(ctx, self.config, member, self._daily_bonus)
            except Exception as exc:
                log.exception("Error with the new character sheet", exc_info=exc)
                return
            equipped = {}
            for slot in Slot:
                if slot is Slot.two_handed:
                    continue
                item = getattr(c, slot.name)
                if item is not None and item.rarity is Rarities.set:
                    equipped.setdefault(item.name, item)
            in_pack = {n: i for n, i in c.backpack.items() if i.rarity is Rarities.set}
            matches = self._fuzzy_find(piece, sorted(set(in_pack) | set(equipped)))
            if not await self._send_matches(ctx, piece, matches):
                return
            name = matches[0]

            removed_pack = 0
            if name in in_pack:
                owned = c.backpack[name].owned
                removed_pack = min(amount, owned)
                if removed_pack >= owned:
                    del c.backpack[name]
                else:
                    c.backpack[name].owned -= removed_pack
            removed_worn = False
            if removed_pack < amount and name in equipped:
                item = equipped[name]
                if item.slot is Slot.two_handed:
                    c.left = None
                    c.right = None
                else:
                    setattr(c, item.slot.name, None)
                removed_worn = True
            await self.config.user(member).set(await c.to_json(ctx, self.config))

        parts = []
        if removed_pack:
            parts.append(_("{n}x from their backpack").format(n=removed_pack))
        if removed_worn:
            parts.append(_("the one they were wearing"))
        await ctx.send(
            _("Removed **{item}** from {member}: {where}.").format(
                item=name, member=escape(member.display_name), where=_(" and ").join(parts)
            )
        )
