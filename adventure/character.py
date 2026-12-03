# -*- coding: utf-8 -*-
import logging
import time
from typing import List, Optional, Union

import discord
from beautifultable import ALIGN_LEFT, BeautifulTable
from redbot.core import commands
from redbot.core.i18n import Translator
from redbot.core.utils import AsyncIter
from redbot.core.utils.chat_formatting import bold, box, humanize_list, humanize_number

from .abc import AdventureMixin
from .bank import bank
from .charsheet import Character, Item
from .constants import Rarities, Slot
from .converters import EquipableItemConverter, EquipmentConverter, SkillConverter
from .helpers import ConfirmView, _title_case, escape, smart_embed
from .menus import BaseMenu, SimpleSource

_ = Translator("Adventure", __file__)

log = logging.getLogger("red.cogs.adventure")


class CharacterCommands(AdventureMixin):
    """This class handles character sheet adjustments by the player"""

    @commands.hybrid_command(name="skill")
    @commands.cooldown(rate=1, per=2, type=commands.BucketType.user)
    async def skill(
        self,
        ctx: commands.Context,
        skill: Optional[SkillConverter] = None,
        amount: int = 1,
    ):
        """This allows you to spend skillpoints.

        `[p]skill attack/charisma/intelligence`
        `[p]skill reset` Will allow you to reset your skill points for a cost.
        """
        if self.in_adventure(ctx):
            return await smart_embed(
                ctx,
                _("The skill cleric is back in town and the monster ahead of you is demanding your attention."),
                ephemeral=True,
            )
        if not await self.allow_in_dm(ctx):
            return await smart_embed(ctx, _("This command is not available in DM's on this bot."))
        if amount < 1:
            return await smart_embed(ctx, _("Nice try :smirk:"), ephemeral=True)
        skill = skill.value if skill is not None else None  # type: ignore This returns an enum now
        await ctx.defer()
        async with self.get_lock(ctx.author):
            try:
                c = await Character.from_json(ctx, self.config, ctx.author, self._daily_bonus)
            except Exception as exc:
                log.exception("Error with the new character sheet", exc_info=exc)
                return
            if skill == "reset":
                last_reset = await self.config.user(ctx.author).last_skill_reset()
                if last_reset + 3600 > time.time():
                    return await smart_embed(ctx, _("You reset your skills within the last hour, try again later."))
                bal = c.bal
                currency_name = await bank.get_currency_name(
                    ctx.guild,
                )
                offering = min(int(bal / 5 + (c.total_int // 3)), 1000000000)
                if not await bank.can_spend(ctx.author, offering):
                    return await smart_embed(
                        ctx,
                        _("{author.mention}, you don't have enough {name}.").format(
                            author=ctx.author, name=await bank.get_currency_name(ctx.guild)
                        ),
                    )
                view = ConfirmView(60, ctx.author)
                await ctx.send(
                    _(
                        "{author}, this will cost you at least {offering} {currency_name}.\n"
                        "You currently have {bal}. Do you want to proceed?"
                    ).format(
                        author=bold(ctx.author.display_name),
                        offering=humanize_number(offering),
                        currency_name=currency_name,
                        bal=humanize_number(bal),
                    ),
                    view=view,
                )
                await view.wait()

                if view.confirmed:
                    c.skill["pool"] += c.skill["att"] + c.skill["cha"] + c.skill["int"]
                    c.skill["att"] = 0
                    c.skill["cha"] = 0
                    c.skill["int"] = 0
                    await self.config.user(ctx.author).set(await c.to_json(ctx, self.config))
                    await self.config.user(ctx.author).last_skill_reset.set(int(time.time()))
                    await bank.withdraw_credits(ctx.author, offering)
                    await smart_embed(
                        ctx,
                        _("{}, your skill points have been reset.").format(bold(ctx.author.display_name)),
                    )
                else:
                    await smart_embed(
                        ctx,
                        _("Don't play games with me, {}.").format(bold(ctx.author.display_name)),
                    )
                return

            if c.skill["pool"] <= 0:
                return await smart_embed(
                    ctx,
                    _("{}, you do not have unspent skillpoints.").format(bold(ctx.author.display_name)),
                )
            elif c.skill["pool"] < amount:
                return await smart_embed(
                    ctx,
                    _("{}, you only have {} unspent skillpoints.").format(
                        bold(ctx.author.display_name), c.skill["pool"]
                    ),
                )
            if skill is None:
                command1 = f"{ctx.clean_prefix}skill attack"
                command2 = f"{ctx.clean_prefix}skill charisma"
                command3 = f"{ctx.clean_prefix}skill intelligence"
                if ctx.interaction:
                    command1 = f"{ctx.clean_prefix}adventure skill attack"
                    command2 = f"{ctx.clean_prefix}adventure skill charisma"
                    command3 = f"{ctx.clean_prefix}adventure skill intelligence"
                await smart_embed(
                    ctx,
                    _(
                        "{author}, you currently have {skillpoints} unspent skillpoints.\n"
                        "If you want to put them towards a permanent attack, "
                        "charisma or intelligence bonus, use "
                        "`{command1}`, `{command2}` or "
                        "`{command3}`"
                    ).format(
                        author=escape(ctx.author.display_name),
                        skillpoints=str(c.skill["pool"]),
                        command1=command1,
                        command2=command2,
                        command3=command3,
                    ),
                )
            else:
                att = ["attack", "att", "atk"]
                cha = ["diplomacy", "charisma", "cha", "dipl"]
                intel = ["intelligence", "intellect", "int", "magic"]
                if skill not in att + cha + intel:
                    return await smart_embed(
                        ctx, _("Don't try to fool me! There is no such thing as {}.").format(skill)
                    )
                elif skill in att:
                    c.skill["pool"] -= amount
                    c.skill["att"] += amount
                    spend = "attack"
                elif skill in cha:
                    c.skill["pool"] -= amount
                    c.skill["cha"] += amount
                    spend = "charisma"
                elif skill in intel:
                    c.skill["pool"] -= amount
                    c.skill["int"] += amount
                    spend = "intelligence"
                await self.config.user(ctx.author).set(await c.to_json(ctx, self.config))
                await smart_embed(
                    ctx,
                    _(
                        "{author}, you permanently raised your {spend} value by {amount}. "
                        "You have {remaining} unspent skillpoints left."
                    ).format(
                        author=bold(ctx.author.display_name),
                        spend=spend,
                        amount=amount,
                        remaining=c.skill["pool"],
                    ),
                )

    @commands.hybrid_command(name="setinfo")
    @commands.bot_has_permissions(add_reactions=True, embed_links=True)
    async def set_show(self, ctx: commands.Context, *, set_name: str = None):
        """Show set bonuses for the specified set."""

        set_list = humanize_list(sorted([f"`{i}`" for i in self.SET_BONUSES.keys()], key=str.lower))
        if set_name is None:
            return await smart_embed(
                ctx,
                _("Use this command with one of the following set names: \n{sets}").format(sets=set_list),
                ephemeral=True,
            )

        title_cased_set_name = await _title_case(set_name)
        sets = self.SET_BONUSES.get(title_cased_set_name)
        if sets is None:
            return await smart_embed(
                ctx,
                _("`{input}` is not a valid set.\n\nPlease use one of the following full set names: \n{sets}").format(
                    input=title_cased_set_name, sets=set_list
                ),
                ephemeral=True,
            )
        await ctx.defer()
        try:
            c = await Character.from_json(ctx, self.config, ctx.author, self._daily_bonus)
        except Exception as exc:
            log.exception("Error with the new character sheet", exc_info=exc)
            return

        pieces = [
            Item.from_json(ctx, {name: data})
            for name, data in self.TR_GEAR_SET.items()
            if data["set"] == title_cased_set_name
        ]
        await ctx.send(view=self._set_info_view(c, title_cased_set_name, sets, pieces))

    def _set_info_view(
        self, c: Character, set_name: str, bonuses: List[dict], pieces: List[Item]
    ) -> discord.ui.LayoutView:
        """Build the components v2 layout for `setinfo`."""
        stats = ("att", "cha", "int", "dex", "luck")
        labels = ("ATT", "CHA", "INT", "DEX", "LUCK")
        mults = (("statmult", _("Stats")), ("xpmult", _("XP")), ("cpmult", _("Currency")))
        total_parts = max([b.get("parts", 0) for b in bonuses] + [len(pieces)])

        def signed(n: int) -> str:
            return f"+{humanize_number(n)}" if n > 0 else humanize_number(n)

        def stat_line(values) -> str:
            return " · ".join(f"{signed(v)} {label}" for v, label in zip(values, labels))

        def weight(item: Item) -> int:
            return 2 if item.slot is Slot.two_handed else 1

        # Which pieces the user has: worn, in the backpack, or neither.
        worn = {i.name for i in c.get_current_equipment() if i.set == set_name}
        in_pack = {i.name for i in c.backpack.values() if i.set == set_name} - worn

        # Header
        header = _("## {set_name}\n{parts}-piece set").format(set_name=set_name, parts=total_parts)
        if pieces:
            base_lvl = max(i.lvl for i in pieces)
            your_lvl = max(c.equip_level(i) for i in pieces)
            header += _(" · Equip level {lvl}").format(lvl=humanize_number(base_lvl))
            if your_lvl != base_lvl:
                header += _(" ({lvl} for you after rebirths)").format(lvl=humanize_number(your_lvl))
        header += _("\nYou're wearing **{worn}/{parts}** · own **{owned}/{parts}**").format(
            worn=len(worn), owned=len(worn) + len(in_pack), parts=total_parts
        )

        # Item stats: one line when every piece is the same, otherwise the full-set total only.
        totals = [sum(getattr(i, s) * weight(i) for i in pieces) for s in stats]
        per_piece = {tuple(getattr(i, s) for s in stats) for i in pieces}
        item_text = _("### Item stats\n")
        if len(per_piece) == 1 and all(i.slot is not Slot.two_handed for i in pieces):
            item_text += _("Each piece: {stats}\n").format(stats=stat_line(next(iter(per_piece))))
            item_text += _("Full set ({n} × each): {stats}").format(n=len(pieces), stats=stat_line(totals))
        else:
            item_text += _("Full set: {stats}").format(stats=stat_line(totals))

        # Bonus tiers, as running totals since tiers stack.
        tier_lines = [_("### Set bonuses\n-# Tiers stack, so each line is everything you get at that many pieces.")]
        flat = [0] * len(stats)
        running = {key: 1.0 for key, _label in mults}
        for bonus in sorted(bonuses, key=lambda b: b.get("parts", 0)):
            parts = bonus.get("parts", 0)
            flat = [f + bonus.get(s, 0) for f, s in zip(flat, stats)]
            previous = dict(running)
            for key, _label in mults:
                running[key] += bonus.get(key, 1) - 1
            mark = "\N{WHITE HEAVY CHECK MARK}" if len(worn) >= parts else "\N{WHITE LARGE SQUARE}"
            mult_text = " · ".join(f"{label} ×{round(running[key], 2):g}" for key, label in mults)
            drops = [label for key, label in mults if running[key] < previous[key]]
            line = f"{mark} **{parts}** — {stat_line(flat)}\n-# {mult_text}"
            if drops:
                line += _(" · \N{WARNING SIGN}\N{VARIATION SELECTOR-16} {stats} drops").format(
                    stats=humanize_list(drops)
                )
            tier_lines.append(line)

        # What a full set adds up to, with the same formula as Character.get_stat_value.
        full_text = _("### Full set result\n{stats}\n-# Item stats × {mult:g} + flat bonus. The stat multiplier applies to all your gear.").format(
            stats=stat_line([int(t * running["statmult"]) + f for t, f in zip(totals, flat)]),
            mult=round(running["statmult"], 2),
        )

        # Piece checklist
        piece_lines = [_("### Pieces")]
        for item in sorted(pieces, key=lambda i: i.slot.get_name()):
            if item.name in worn:
                mark = "\N{WHITE HEAVY CHECK MARK}"
            elif item.name in in_pack:
                mark = "\N{SCHOOL SATCHEL}"
            else:
                mark = "\N{WHITE LARGE SQUARE}"
            piece_lines.append(f"{mark} {item.name} — {item.slot.get_name()}")
        piece_lines.append(_("-# \N{WHITE HEAVY CHECK MARK} wearing · \N{SCHOOL SATCHEL} in backpack · \N{WHITE LARGE SQUARE} missing"))

        container = discord.ui.Container(accent_colour=discord.Colour.red())
        sections = [header, item_text, "\n".join(tier_lines), full_text, "\n".join(piece_lines)]
        if not pieces:
            sections = [header, "\n".join(tier_lines)]
        for i, section in enumerate(sections):
            if i:
                container.add_item(discord.ui.Separator())
            container.add_item(discord.ui.TextDisplay(section))
        view = discord.ui.LayoutView(timeout=None)
        view.add_item(container)
        return view

    @set_show.autocomplete("set_name")
    async def set_show_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> List[discord.app_commands.Choice]:
        choices = [
            discord.app_commands.Choice(name=i, value=i)
            for i in self.SET_BONUSES.keys()
            if current.lower() in i.lower()
        ]
        return choices[:25]

    @commands.hybrid_command()
    @commands.bot_has_permissions(add_reactions=True)
    async def stats(self, ctx: commands.Context, *, user: Union[discord.Member, discord.User] = None):
        """This draws up a character sheet of you or an optionally specified member."""
        if not await self.allow_in_dm(ctx):
            return await smart_embed(ctx, _("This command is not available in DM's on this bot."))
        if user is None:
            user = ctx.author
        if user.bot:
            return
        try:
            c = await Character.from_json(ctx, self.config, user, self._daily_bonus)
        except Exception:
            log.exception("Error with the new character sheet")
            return
        await ctx.defer()
        items = c.get_current_equipment(return_place_holder=True)
        msg = _("{}'s Character Sheet\n\n").format(escape(user.display_name))
        msg_len = len(msg)
        items_names = set()
        rows = []
        msgs = []
        async for index, item in AsyncIter(items, steps=100).enumerate(start=1):
            item_name = str(item)
            slots = item.slot
            slot_name = item.slot.get_name()
            if (item_name, slots, slot_name) in items_names:
                continue
            items_names.add((item_name, slots, slot_name))
            rows.append(item)
        tables = await c.make_backpack_tables(rows, msg)
        for t in tables:
            msgs.append(str(t))
        await BaseMenu(
            source=SimpleSource([box(c, lang="ansi"), *msgs]),
            delete_message_after=True,
            clear_reactions_after=True,
            timeout=180,
        ).start(ctx=ctx)

    @commands.hybrid_command()
    async def unequip(self, ctx: commands.Context, *, item: EquipmentConverter):
        """This stashes a specified equipped item into your backpack.

        Use `[p]unequip name of item` or `[p]unequip slot`
        """
        if self.in_adventure(ctx):
            return await smart_embed(
                ctx,
                _("You tried to unequip your items, but the monster ahead of you looks mighty hungry..."),
                ephemeral=True,
            )
        if not await self.allow_in_dm(ctx):
            return await smart_embed(ctx, _("This command is not available in DM's on this bot."))
        await ctx.defer()
        async with self.get_lock(ctx.author):
            try:
                c = await Character.from_json(ctx, self.config, ctx.author, self._daily_bonus)
            except Exception as exc:
                log.exception("Error with the new character sheet", exc_info=exc)
                return
            slots = [
                "head",
                "neck",
                "chest",
                "gloves",
                "belt",
                "legs",
                "boots",
                "left",
                "right",
                "ring",
                "charm",
            ]
            msg = ""
            if isinstance(item, list):
                for i in item:
                    await c.unequip_item(i)
                msg = _("{author} unequipped all their items and put them into their backpack.").format(
                    author=escape(ctx.author.display_name)
                )
            elif item in slots:
                current_item = getattr(c, item, None)
                if not current_item:
                    msg = _("{author}, you do not have an item equipped in the {item} slot.").format(
                        author=escape(ctx.author.display_name), item=item
                    )
                    return await ctx.send(box(msg, lang="ansi"))
                await c.unequip_item(current_item)
                msg = _("{author} removed the {current_item} and put it into their backpack.").format(
                    author=escape(ctx.author.display_name), current_item=current_item
                )
            else:
                for current_item in c.get_current_equipment():
                    if item.name.lower() in current_item.name.lower():
                        await c.unequip_item(current_item)
                        msg = _("{author} removed the {current_item} and put it into their backpack.").format(
                            author=escape(ctx.author.display_name), current_item=current_item
                        )
                        # We break if this works because unequip
                        # will autmatically remove multiple items
                        break
            if msg:
                await ctx.send(box(msg, lang="ansi"))
                await self.config.user(ctx.author).set(await c.to_json(ctx, self.config))
            else:
                await smart_embed(
                    ctx,
                    _("{author}, you do not have an item matching {item} equipped.").format(
                        author=escape(ctx.author.display_name), item=item
                    ),
                )

    @commands.hybrid_command()
    async def equip(self, ctx: commands.Context, *, item: EquipableItemConverter):
        """This equips an item from your backpack."""
        if self.in_adventure(ctx):
            return await smart_embed(
                ctx, _("You tried to equip your item but the monster ahead nearly decapitated you."), ephemeral=True
            )
        if not await self.allow_in_dm(ctx):
            return await smart_embed(ctx, _("This command is not available in DM's on this bot."))

        await ctx.invoke(self.backpack_equip, equip_item=item)
