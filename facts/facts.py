import asyncio
import logging

import aiohttp
import discord
from redbot.core import commands
from redbot.core.bot import Red

log = logging.getLogger("red.facts")

FACT_URL = "https://uselessfacts.jsph.pl/api/v2/facts/random"


class Facts(commands.Cog):
    """Random useless facts."""

    def __init__(self, bot: Red):
        self.bot = bot
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))

    async def cog_unload(self):
        await self.session.close()

    async def red_delete_data_for_user(self, **kwargs):
        """Nothing to delete."""
        return

    async def fetch_fact(self) -> str:
        async with self.session.get(
            FACT_URL, params={"language": "en"}, headers={"Accept": "application/json"}
        ) as resp:
            resp.raise_for_status()
            data = await resp.json()
        return data["text"]

    @commands.hybrid_command(name="ray")
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def ray(self, ctx: commands.Context):
        """Get a random useless fact."""
        async with ctx.typing():
            try:
                fact = await self.fetch_fact()
            except (aiohttp.ClientError, KeyError, ValueError, asyncio.TimeoutError) as e:
                log.warning("Failed to fetch fact: %r", e)
                await ctx.send("Couldn't fetch a fact right now, try again later.")
                return
        await ctx.send(fact, allowed_mentions=discord.AllowedMentions.none())
