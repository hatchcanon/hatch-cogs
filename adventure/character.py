# -*- coding: utf-8 -*-
import logging
import time
from datetime import datetime
from typing import List, Optional, Union

import discord
from discord.utils import escape_markdown
from beautifultable import ALIGN_LEFT, BeautifulTable
from redbot.core import commands
from redbot.core.i18n import Translator
from redbot.core.utils.chat_formatting import bold, box, humanize_list, humanize_number

from .abc import AdventureMixin
from .bank import bank
from .charsheet import Character, Item
from .constants import HeroClasses, Rarities, Slot
from .converters import EquipableItemConverter, EquipmentConverter, SkillConverter
from .helpers import ConfirmView, _title_case, escape, smart_embed

_ = Translator("Adventure", __file__)

log = logging.getLogger("red.cogs.adventure")


class SetInfoView(discord.ui.LayoutView):
    """The `setinfo` card, with a Close button only the person who asked can use."""

    def __init__(self, author_id: int, container: discord.ui.Container):
        super().__init__(timeout=300)
        self.author_id = author_id
        self.message: Optional[discord.Message] = None
        self.container = container
        self.close_row = discord.ui.ActionRow()
        close = discord.ui.Button(label=_("Close"), style=discord.ButtonStyle.secondary, emoji="❌")
        close.callback = self.close
        self.close_row.add_item(close)
        container.add_item(discord.ui.Separator())
        container.add_item(self.close_row)
        self.add_item(container)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(_("Only the person who asked can close this."), ephemeral=True)
            return False
        return True

    async def close(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.defer()
        await interaction.delete_original_response()

    async def on_timeout(self):
        # Drop the button once it stops working, so nobody clicks a dead one.
        self.container.remove_item(self.close_row)
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class StatsView(discord.ui.LayoutView):
    """The `stats` card: a character sheet, with Equipment and Class pages behind buttons."""

    STATS = ("att", "cha", "int", "dex", "luck")
    LABELS = ("ATT", "CHA", "INT", "DEX", "LUCK")

    def __init__(self, author_id: int, c: Character, colour: discord.Colour):
        super().__init__(timeout=300)
        self.author_id = author_id
        self.c = c
        self.colour = colour
        self.message: Optional[discord.Message] = None
        self.container: Optional[discord.ui.Container] = None
        self.button_row: Optional[discord.ui.ActionRow] = None
        self.show("sheet")

    # --- helpers -------------------------------------------------------------------------

    @property
    def hc(self) -> HeroClasses:
        if self.c.heroclass and "name" in self.c.heroclass:
            return self.c.hc
        return HeroClasses.hero

    def pet_text(self) -> Optional[str]:
        if self.hc is not HeroClasses.ranger:
            return None
        pet = self.c.heroclass.get("pet") or {}
        if not pet:
            return _("Pet: none")
        servant = any(x in self.c.sets for x in ["The Supreme One", "Ainz Ooal Gown"]) and pet.get("name") in [
            "Albedo",
            "Rubedo",
            "Guardians of Nazarick",
        ]
        label = _("Servant") if servant else _("Pet")
        text = f"{label}: {escape_markdown(pet.get('name', ''))}"
        bonuses = pet.get("bonuses", {})
        reward = round((pet.get("bonus", 1) - 1) * 100)
        if reward:
            how_often = _("every adventure") if bonuses.get("always") else _("1 in 5 adventures")
            text += _(" · +{reward}% XP & currency ({how_often})").format(reward=reward, how_often=how_often)
        if bonuses.get("crit"):
            text += _(" · Crit {crit}").format(crit=bonuses["crit"])
        return text

    def equipped(self) -> List[tuple]:
        """(slot label, item or None) for every slot, with a two-handed item shown once."""
        rows = []
        for slot in Slot:
            if slot is Slot.two_handed:
                continue
            item = getattr(self.c, slot.name)
            if slot is Slot.right and item is not None and item.slot is Slot.two_handed:
                continue
            label = item.slot.get_name() if item is not None and item.slot is Slot.two_handed else slot.get_name()
            rows.append((label, item))
        return rows

    def set_progress(self) -> List[str]:
        worn = {}
        for _label, item in self.equipped():
            if item is not None and item.set:
                names, parts = worn.get(item.set, (set(), item.parts))
                names.add(item.name)
                worn[item.set] = (names, parts)
        lines = []
        for set_name, (names, parts) in sorted(worn.items()):
            done = " \N{WHITE HEAVY CHECK MARK}" if len(names) >= parts else ""
            lines.append(f"{escape_markdown(set_name)} {len(names)}/{parts}{done}")
        return lines

    @staticmethod
    def pct(mult: float) -> str:
        value = round((mult - 1) * 100)
        return f"+{value}%" if value >= 0 else f"{value}%"

    # --- pages ---------------------------------------------------------------------------

    def sheet_sections(self) -> List[str]:
        c = self.c
        name = escape_markdown(c.user.display_name)
        header = _("## {name}\nLevel {lvl} {hc} · Rebirths {rebirths} · Max level {maxlevel}").format(
            name=name,
            lvl=humanize_number(min(c.lvl, c.maxlevel)),
            hc=self.hc.class_name,
            rebirths=humanize_number(c.rebirths),
            maxlevel=humanize_number(c.maxlevel),
        )
        if c.lvl >= c.maxlevel:
            header += _("\n-# \N{WARNING SIGN}\N{VARIATION SELECTOR-16} Max level reached. Rebirth to keep gaining levels and XP.")
        else:
            header += _("\nXP {xp} / {next_lvl}").format(
                xp=humanize_number(round(c.exp)), next_lvl=humanize_number(int((c.lvl + 1) ** 3.5))
            )

        totals = (c.total_att, c.total_cha, c.total_int, c.dex, c.luck)
        stats = _("### Stats\n") + " · ".join(
            f"**{label}** {humanize_number(value)}" for label, value in zip(self.LABELS, totals)
        )
        skill_bits = [
            f"+{humanize_number(c.skill[key])} {label}"
            for key, label in (("att", "ATT"), ("cha", "CHA"), ("int", "INT"))
            if c.skill.get(key, 0)
        ]
        stats += _("\n-# Includes gear, rebirths and set bonuses")
        stats += _(", plus skill points ({skills}).").format(skills=", ".join(skill_bits)) if skill_bits else "."

        bonus = c.gear_set_bonus
        daymult = c.daily_bonus.get(str(datetime.today().isoweekday()), 0)
        bonuses = _("### Bonuses\nStats {stat} · XP {xp} · Currency {cp}").format(
            stat=self.pct(bonus.get("statmult", 1)),
            xp=self.pct(bonus.get("xpmult", 1) + daymult),
            cp=self.pct(bonus.get("cpmult", 1) + daymult),
        )
        if daymult:
            bonuses += _(" · \N{PARTY POPPER} Daily bonus")
        flat = [
            f"+{humanize_number(bonus.get(s, 0))} {label}" if bonus.get(s, 0) > 0 else f"{humanize_number(bonus.get(s, 0))} {label}"
            for s, label in zip(self.STATS, self.LABELS)
            if bonus.get(s, 0)
        ]
        if flat:
            bonuses += _("\nFlat set bonus: {flat}").format(flat=" · ".join(flat))
        progress = self.set_progress()
        bonuses += _("\nSets: {sets}").format(sets=" · ".join(progress) if progress else _("none"))

        footer = _("\N{MONEY BAG} {bal} · \N{SCHOOL SATCHEL} {bp}/{bp_total} · Unspent skill points: {pool}").format(
            bal=humanize_number(c.bal),
            bp=humanize_number(len(c.backpack)),
            bp_total=c.get_backpack_slots(),
            pool=humanize_number(max(c.skill.get("pool", 0), 0)),
        )
        pet = self.pet_text()
        if pet:
            footer += f"\n{pet}"
        return [header, stats, bonuses, footer]

    def equipment_sections(self) -> List[str]:
        c = self.c
        mult = c.gear_set_bonus.get("statmult", 1)
        header = _("## {name}'s equipment\n-# Stats are ATT / CHA / INT / DEX / LUCK, after your ×{mult:g} stat multiplier.").format(
            name=escape_markdown(c.user.display_name), mult=round(mult, 2)
        )
        lines = []
        for label, item in self.equipped():
            if item is None:
                lines.append(_("**{slot}** · *empty*").format(slot=label))
                continue
            weight = 2 if item.slot is Slot.two_handed else 1
            values = " / ".join(humanize_number(int(getattr(item, s) * weight * mult)) for s in self.STATS)
            need = c.equip_level(item)
            details = [values, _("Lvl {lvl}").format(lvl=humanize_number(need))]
            if need > c.lvl:
                details[-1] += " \N{WARNING SIGN}\N{VARIATION SELECTOR-16}"
            if item.rarity in [Rarities.legendary, Rarities.event, Rarities.ascended] and item.degrade >= 0:
                details.append(_("Degrade {n}").format(n=item.degrade))
            if item.set:
                details.append(escape_markdown(item.set))
            emoji = Rarities.emojis().get(item.rarity, "")
            lines.append(f"**{label}** · {emoji} {escape_markdown(item.name)}\n-# " + " · ".join(details))
        return [header, "\n".join(lines)]

    def class_sections(self) -> List[str]:
        text = f"## {self.hc.class_name}\n{self.hc.desc()}"
        pet = self.pet_text()
        if pet:
            text += f"\n\n{pet}"
        return [text]

    # --- layout --------------------------------------------------------------------------

    def show(self, page: str):
        sections = {
            "sheet": self.sheet_sections,
            "equipment": self.equipment_sections,
            "class": self.class_sections,
        }[page]()
        self.clear_items()
        container = discord.ui.Container(accent_colour=self.colour)
        for i, section in enumerate(sections):
            if i:
                container.add_item(discord.ui.Separator())
            container.add_item(discord.ui.TextDisplay(section))

        row = discord.ui.ActionRow()
        if page == "sheet":
            buttons = [
                (_("Equipment"), "\N{SHIELD}\N{VARIATION SELECTOR-16}", "equipment"),
                (_("Class"), "\N{OPEN BOOK}", "class"),
            ]
        else:
            buttons = [(_("Back"), "\N{LEFTWARDS BLACK ARROW}\N{VARIATION SELECTOR-16}", "sheet")]
        for label, emoji, target in buttons:
            button = discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.primary)
            button.callback = self._go_to(target)
            row.add_item(button)
        close = discord.ui.Button(label=_("Close"), emoji="\N{CROSS MARK}", style=discord.ButtonStyle.secondary)
        close.callback = self.close
        row.add_item(close)
        container.add_item(discord.ui.Separator())
        container.add_item(row)
        self.add_item(container)
        self.container, self.button_row = container, row

    def _go_to(self, page: str):
        async def callback(interaction: discord.Interaction):
            self.show(page)
            await interaction.response.edit_message(view=self)

        return callback

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                _("Only the person who used this command can use these buttons."), ephemeral=True
            )
            return False
        return True

    async def close(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.defer()
        await interaction.delete_original_response()

    async def on_timeout(self):
        # Drop the buttons once they stop working, so nobody clicks dead ones.
        if self.container is not None and self.button_row is not None:
            self.container.remove_item(self.button_row)
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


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
        view = self._set_info_view(ctx.author.id, c, title_cased_set_name, sets, pieces)
        view.message = await ctx.send(view=view)

    def _set_info_view(
        self, author_id: int, c: Character, set_name: str, bonuses: List[dict], pieces: List[Item]
    ) -> "SetInfoView":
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
        return SetInfoView(author_id, container)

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
        view = StatsView(ctx.author.id, c, await ctx.embed_colour())
        view.message = await ctx.send(view=view)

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
