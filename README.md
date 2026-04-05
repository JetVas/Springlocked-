# Springlocked! Discord Bot

This project runs a Discord moderation bot for the `Springlocked!` server.

## Setup

1. Install dependencies:
   - `pip install discord.py python-dotenv aiohttp`
2. Invite the bot to your server from the Discord Developer Portal.
3. In the bot settings, enable these privileged intents:
   - `Server Members Intent`
   - `Message Content Intent`
   - `Presence Intent`
4. Put your real bot token in `.env`.
5. Run the bot:
   - `python3 main.py`

## Notes

- The bot uses the `S!` command prefix.
- Moderation includes warnings, mute/unmute, timeout/untimeout, tempban, permanent ban, softban, slowmode, lock/unlock, nickname tools, message purge commands, and paginated `S!banslist` / `S!mutedlists` views.
- The ticket system is deployed with `S!settickets`, and it posts a three-button support panel for Game Support, Server Support, and Role Request tickets.
- Ticket channels include private intake forms, claim/close/transcript buttons, and staff commands like `S!closeticket`, `S!addticketuser`, `S!removeticketuser`, and `S!tickettranscript`.
- The bot now auto-reconnects and auto-restarts after unexpected disconnects, but it still needs to run on a machine or host that stays online.
- On this Mac, the included `launchd` service can keep exactly one bot instance running in the background automatically.
- For moderation logging, create one of these text channels:
  - `bot-logs`
  - `mod-logs`
  - `moderation-logs`
- Because the token was shared in chat, regenerate it in the Discord Developer Portal after testing and update `.env` with the new one.
