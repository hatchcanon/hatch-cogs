from .roulette import Roulette

__red_end_user_data_statement__ = (
    "This cog does not store any end user data. "
    "All balance data is handled through Red-DiscordBot's built-in bank system."
)


async def setup(bot):
    """Load the Roulette cog"""
    await bot.add_cog(Roulette(bot))
