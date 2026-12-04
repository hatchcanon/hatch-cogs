from .facts import Facts

__red_end_user_data_statement__ = "This cog does not store any end user data."


async def setup(bot):
    """Load the Facts cog"""
    await bot.add_cog(Facts(bot))
