<h1 align="center">
  <img src="https://i.imgur.com/9RQ9eIH.png" height="200">
</h1>

<p align="center">
  <a href="https://www.python.org/downloads/">
    <img alt="PyPI - Python Version" src="https://img.shields.io/pypi/pyversions/Red-Discordbot">
  </a>
  <a href="#">
    <img src="https://img.shields.io/badge/Made%20for-Red%20v3-red?logo=discord" alt="Made for Red">
  </a>
</p>
<h4 align="center">Cogs made for Red-DiscordBot.</h4>

## Installation

```
[p]repo add hatch-cogs https://github.com/hatchcanon/hatch-cogs
[p]cog install hatch-cogs <cog>
[p]load <cog>
```

Cogs with slash commands need `[p]slash sync` after loading.

## Cogs

### Games

| Cog | What it does | Commands |
|-----|--------------|----------|
| **adventure** | RPG for Discord, based on the GoblinsComic Adventure Party cog (aikaterna's gobcog). | `[p]adventure`, `[p]help Adventure` |
| **adventurehelper** | Strategic advice for adventure encounters based on enemy attributes, plus forge simulator and stat tools. Requires **adventure**. | `[p]adventurehelper toggle`, `[p]forgesim` |
| **idlecord** | Idle hero-collector RPG: collect heroes from four factions, build a five-hero formation, push the campaign and ascend while idle loot piles up. | `[p]idlecord start`, `[p]idlecord summon`, `[p]idlecord campaign` |
| **dicegame** | Animal dice betting with 30-second rounds, paid through the Red bank, with a won/lost leaderboard. | `/dicegame`, `/diceleaderboard` |
| **roulette** | Single-zero roulette with inside bets (straight, split, street, corner, first four, six line) and outside bets (red/black, odd/even, low/high, dozens, columns), paid through the Red bank. | `[p]roulette <amount> <bet>`, `[p]roulettebets` |
| **wordle** | Tracks Wordle results pasted in a channel, with per-member stats and a leaderboard. | `[p]wordlechannel`, `[p]wordlestats`, `[p]wordletop` |

### Utility

| Cog | What it does | Commands |
|-----|--------------|----------|
| **riotgameping** | Ping for Valorant or League games with Join buttons. Waits for 4 players for 30 minutes by default; both can be changed. | `/val`, `/lol`, `[p]gamepingset` |
| **emojisteal** | Copy emojis and stickers from other servers into yours, and list what a server already has. | `[p]emote copy`, `[p]sticker copy` |
| **utility** | Misc tools. Womp finds you something random and an AI (Gemini or OpenRouter) narrates it D&D style. | `[p]womp forage`, `/womp` |
| **facts** | Posts a random fact from [uselessfacts.jsph.pl](https://uselessfacts.jsph.pl/). | `[p]ray` |
| **teamgenerator** | Splits your voice channel into teams for custom games, optionally with a random Valorant or CS:GO map. | `[p]team [val\|csgo]` |
