#!/usr/bin/env python3

"""Springlocked! Discord moderation bot with role-based priority."""

from __future__ import annotations

import os
import sys
import logging
import json
import asyncio
import re
import fcntl
import io
import aiohttp
import discord
from discord.ext import commands
from datetime import datetime, timedelta
from dotenv import load_dotenv
from typing import Any, Optional, Union, cast

logging.basicConfig(level=logging.INFO)
load_dotenv()

ROLE_HIERARCHY = [
    'Junior Mod',
    'Moderator',
    'Senior Mod',
    'Head Mod',
    'Administrator',
]

WARN_STORE = 'warns.json'
IP_STORE = 'ip_enforcement.json'
TEMPBAN_STORE = 'tempbans.json'
TICKET_STORE = 'tickets.json'

if not os.path.exists(WARN_STORE):
    with open(WARN_STORE, 'w', encoding='utf-8') as f:
        json.dump({}, f)

if not os.path.exists(IP_STORE):
    with open(IP_STORE, 'w', encoding='utf-8') as f:
        json.dump({}, f)

if not os.path.exists(TEMPBAN_STORE):
    with open(TEMPBAN_STORE, 'w', encoding='utf-8') as f:
        json.dump({}, f)

if not os.path.exists(TICKET_STORE):
    with open(TICKET_STORE, 'w', encoding='utf-8') as f:
        json.dump({}, f)


WarnStore = dict[str, dict[str, list[str]]]
IPStore = dict[str, dict[str, dict[str, Any]]]
TempbanStore = dict[str, dict[str, dict[str, str]]]
TicketStore = dict[str, dict[str, Any]]
CommandContext = commands.Context[commands.Bot]
GuildMessageChannel = Union[discord.TextChannel, discord.Thread]
LogChannel = Union[discord.TextChannel, discord.Thread]


def load_warns() -> WarnStore:
    with open(WARN_STORE, 'r', encoding='utf-8') as f:
        return cast(WarnStore, json.load(f))


def save_warns(data: WarnStore) -> None:
    with open(WARN_STORE, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)


def load_ip_store() -> IPStore:
    with open(IP_STORE, 'r', encoding='utf-8') as f:
        return cast(IPStore, json.load(f))


def save_ip_store(data: IPStore) -> None:
    with open(IP_STORE, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)


def load_tempban_store() -> TempbanStore:
    with open(TEMPBAN_STORE, 'r', encoding='utf-8') as f:
        return cast(TempbanStore, json.load(f))


def save_tempban_store(data: TempbanStore) -> None:
    with open(TEMPBAN_STORE, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)


def load_ticket_store() -> TicketStore:
    with open(TICKET_STORE, 'r', encoding='utf-8') as f:
        return cast(TicketStore, json.load(f))


def save_ticket_store(data: TicketStore) -> None:
    with open(TICKET_STORE, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)

warn_store = load_warns()
ip_store = load_ip_store()
tempban_store = load_tempban_store()
ticket_store = load_ticket_store()

# Required intents for moderation features
intents = discord.Intents.default()
intents.members = True
intents.guilds = True
intents.messages = True
intents.message_content = True
intents.presences = True

COMMAND_PREFIX = 'S!'
EMBED_BLACK = discord.Color.from_rgb(8, 8, 8)

bot = commands.Bot(command_prefix=COMMAND_PREFIX, intents=intents, description='Springlocked! moderation bot')
BOT_OWNER_ID = 673608574001217539  # set to your Discord user ID if you want owner checks
RYDSINJI_ID = 673608574001217539  # your user ID (same as owner or update as needed)
STAFF_ROLE_ID = 1489038047692718231
ROBLOX_GROUP_ID = 962443550
VERIFICATION_ROLE_IDS = (1489038047583535311, 1489038047109709830)
KEEPALIVE_URL = os.getenv('KEEPALIVE_URL', 'https://your-keepalive-endpoint.example/ping')
BOT_STATUS = discord.Status.dnd
BOT_ACTIVITY = discord.Game('Protecting Springlocked!')
_keepalive_task: Optional[asyncio.Task[None]] = None
_tempban_task: Optional[asyncio.Task[None]] = None
_restart_requested = False
_restart_requested_by = 'system'
_restart_status = 'No update requested.'
LOG_CHANNEL_ID = int(os.getenv('LOG_CHANNEL_ID', '0'))
MODERATION_LOG_CHANNEL_ID = 1489038051639296182
TICKET_TRANSCRIPT_CHANNEL_ID = 1490092885935259818
LOG_CHANNEL_NAMES = ('read-only-bot-token', 'bot-logs', 'mod-logs', 'moderation-logs')
LINK_PATTERN = re.compile(r'https?://\S+', re.IGNORECASE)
RECONNECT_BASE_DELAY = 5
RECONNECT_MAX_DELAY = 300
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
INSTANCE_LOCK_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.springlocked_bot.lock')
_instance_lock_handle: Optional[Any] = None
MAX_TEMPBAN_DAYS = 180


def keepalive_configured() -> bool:
    return bool(KEEPALIVE_URL) and 'your-keepalive-endpoint.example' not in KEEPALIVE_URL


def acquire_instance_lock() -> None:
    global _instance_lock_handle
    lock_handle = open(INSTANCE_LOCK_PATH, 'w', encoding='utf-8')
    try:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        lock_handle.close()
        raise SystemExit('Another Springlocked! bot instance is already running.') from exc
    lock_handle.write(str(os.getpid()))
    lock_handle.flush()
    _instance_lock_handle = lock_handle


def release_instance_lock() -> None:
    global _instance_lock_handle
    if _instance_lock_handle is None:
        return
    try:
        fcntl.flock(_instance_lock_handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        _instance_lock_handle.close()
    finally:
        _instance_lock_handle = None


async def run_process(*args: str, cwd: Optional[str] = None) -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    return process.returncode, stdout.decode('utf-8', errors='replace').strip(), stderr.decode('utf-8', errors='replace').strip()


async def update_codebase() -> str:
    code, _, stderr = await run_process('git', 'rev-parse', '--is-inside-work-tree', cwd=PROJECT_ROOT)
    if code != 0:
        raise RuntimeError(stderr or 'This bot is not running inside a Git repository.')

    code, branch, stderr = await run_process('git', 'branch', '--show-current', cwd=PROJECT_ROOT)
    if code != 0 or not branch:
        raise RuntimeError(stderr or 'Unable to determine the current Git branch.')

    code, upstream, _ = await run_process('git', 'rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{u}', cwd=PROJECT_ROOT)
    if code != 0 or not upstream:
        raise RuntimeError(f'Branch `{branch}` has no upstream remote configured, so auto-update cannot run.')

    pull_code, stdout, stderr = await run_process('git', 'pull', '--rebase', '--autostash', cwd=PROJECT_ROOT)
    if pull_code != 0:
        raise RuntimeError(stderr or stdout or 'Git pull failed.')
    return stdout or f'Updated from `{upstream}`.'


def restart_current_process() -> None:
    release_instance_lock()
    logging.info('Re-executing process for a clean single-instance restart.')
    os.execv(sys.executable, [sys.executable, os.path.abspath(__file__), *sys.argv[1:]])


async def keepalive_loop():
    async with aiohttp.ClientSession() as session:
        while True:
            try:
                async with session.get(KEEPALIVE_URL, timeout=10) as response:
                    logging.info(f'Keepalive ping status: {response.status}')
            except Exception as exc:
                logging.warning(f'Keepalive failure: {exc}')
            await asyncio.sleep(240)


def get_role_priority(member: discord.Member) -> int:
    highest = 1 if any(role.id == STAFF_ROLE_ID for role in member.roles) else 0
    for index, role_name in enumerate(ROLE_HIERARCHY, start=1):
        if discord.utils.get(member.roles, name=role_name):
            highest = max(highest, index)
    return highest


def is_mod_or_admin_member(member: discord.Member, guild: Optional[discord.Guild]) -> bool:
    if guild is None:
        return False
    if member == guild.owner:
        return True
    if BOT_OWNER_ID and member.id == BOT_OWNER_ID:
        return True
    if member.guild_permissions.administrator:
        return True
    if any(role.id == STAFF_ROLE_ID for role in member.roles):
        return True
    return get_role_priority(member) > 0


def require_guild_context(ctx: CommandContext) -> tuple[discord.Guild, discord.Member]:
    guild = ctx.guild
    author = ctx.author
    if guild is None or not isinstance(author, discord.Member):
        raise commands.NoPrivateMessage('This command can only be used in a server.')
    return guild, author


def is_mod_or_admin():
    async def check(ctx: CommandContext) -> bool:
        if not isinstance(ctx.author, discord.Member):
            return False
        return is_mod_or_admin_member(ctx.author, ctx.guild)
    return commands.check(check)


def is_server_admin():
    async def check(ctx: CommandContext) -> bool:
        if not isinstance(ctx.author, discord.Member) or ctx.guild is None:
            return False
        return ctx.author == ctx.guild.owner or ctx.author.guild_permissions.administrator
    return commands.check(check)


def can_manage_target(actor: discord.Member, target: discord.Member) -> bool:
    if actor == target:
        return False
    if target == actor.guild.owner:
        return False
    # Allow bot owner, guild owner, and global administrator always
    if actor == actor.guild.owner:
        return True
    if BOT_OWNER_ID and actor.id == BOT_OWNER_ID:
        return True
    if actor.guild_permissions.administrator:
        return True
    return get_role_priority(actor) > get_role_priority(target)


def normalize_ip_profile_key(profile_key: str) -> str:
    return profile_key.strip().lower().replace(' ', '-')


def get_guild_ip_profiles(guild_id: int) -> dict[str, dict[str, Any]]:
    return ip_store.setdefault(str(guild_id), {})


def get_ip_profile(guild_id: int, profile_key: str, *, create: bool = False) -> Optional[dict[str, Any]]:
    guild_profiles = get_guild_ip_profiles(guild_id)
    normalized_key = normalize_ip_profile_key(profile_key)
    if normalized_key in guild_profiles:
        return guild_profiles[normalized_key]
    if not create:
        return None
    guild_profiles[normalized_key] = {
        'members': [],
        'warnings': [],
        'synced_warn_members': [],
        'sanctions': {
            'mute': {'active': False},
            'timeout': {'active': False},
            'kick': {'active': False},
            'ban': {'active': False},
        },
    }
    return guild_profiles[normalized_key]


def link_member_to_ip_profile(profile: dict[str, Any], member_id: int) -> None:
    member_key = str(member_id)
    if member_key not in profile['members']:
        profile['members'].append(member_key)


def append_warning_entry(guild_id: int, member_id: int, moderator_label: str, reason: str) -> None:
    guild_warns = warn_store.setdefault(str(guild_id), {})
    member_warns = guild_warns.setdefault(str(member_id), [])
    warning = f'[{datetime.utcnow().isoformat()}] {moderator_label}: {reason}'
    member_warns.append(warning)
    save_warns(warn_store)


def get_guild_tempbans(guild_id: int) -> dict[str, dict[str, str]]:
    return tempban_store.setdefault(str(guild_id), {})


def schedule_tempban(guild_id: int, user_id: int, moderator: Union[discord.Member, discord.User], reason: str, expires_at: datetime) -> None:
    guild_tempbans = get_guild_tempbans(guild_id)
    guild_tempbans[str(user_id)] = {
        'reason': reason,
        'moderator': str(moderator),
        'expires_at': expires_at.isoformat(),
    }
    save_tempban_store(tempban_store)


def clear_tempban(guild_id: int, user_id: int) -> bool:
    guild_tempbans = tempban_store.get(str(guild_id), {})
    removed = guild_tempbans.pop(str(user_id), None)
    if removed is not None:
        if not guild_tempbans:
            tempban_store.pop(str(guild_id), None)
        save_tempban_store(tempban_store)
        return True
    return False


async def process_expired_tempbans() -> None:
    now = datetime.utcnow()
    for guild_id_text, guild_tempbans in list(tempban_store.items()):
        guild = bot.get_guild(int(guild_id_text))
        if guild is None:
            continue
        for user_id_text, data in list(guild_tempbans.items()):
            expires_at_raw = data.get('expires_at')
            if not expires_at_raw:
                continue
            try:
                expires_at = datetime.fromisoformat(expires_at_raw)
            except ValueError:
                logging.warning('Invalid tempban expiry for guild %s user %s', guild_id_text, user_id_text)
                clear_tempban(int(guild_id_text), int(user_id_text))
                continue
            if expires_at > now:
                continue
            user_id = int(user_id_text)
            try:
                await guild.unban(discord.Object(id=user_id), reason='Temporary ban expired')
                clear_tempban(guild.id, user_id)
                await log_moderation_action(
                    guild,
                    'Tempban Expired',
                    bot.user or discord.Object(id=user_id),
                    f'User ID {user_id}',
                    f"Temporary ban expired. Original reason: {data.get('reason', 'No reason provided')}",
                    extra=[('Expired At', discord.utils.format_dt(expires_at.replace(tzinfo=discord.utils.utcnow().tzinfo), style='F'))],
                )
            except discord.NotFound:
                clear_tempban(guild.id, user_id)
            except discord.Forbidden:
                logging.warning('Missing permissions to unban expired tempban for %s in guild %s', user_id, guild.id)
            except Exception as exc:
                logging.warning('Failed to process expired tempban for %s in guild %s: %s', user_id, guild.id, exc)


async def tempban_expiry_loop() -> None:
    while True:
        try:
            await process_expired_tempbans()
        except Exception as exc:
            logging.warning('Tempban expiry loop failed: %s', exc)
        await asyncio.sleep(60)


def format_warning_history(entries: list[str]) -> str:
    recent_entries = entries[-10:]
    lines = [f'{index}. {entry}' for index, entry in enumerate(recent_entries, start=max(1, len(entries) - len(recent_entries) + 1))]
    return '\n'.join(lines)


async def resolve_banned_user(guild: discord.Guild, query: str) -> Optional[discord.User]:
    normalized_query = query.strip()
    if normalized_query.isdigit():
        user_id = int(normalized_query)
        async for ban_entry in guild.bans():
            if ban_entry.user.id == user_id:
                return ban_entry.user
        return None

    if '#' in normalized_query:
        name, discriminator = normalized_query.rsplit('#', 1)
    else:
        name, discriminator = normalized_query, None

    async for ban_entry in guild.bans():
        user = ban_entry.user
        if user.name == name and (discriminator is None or user.discriminator == discriminator):
            return user
    return None


TICKET_TYPES: dict[str, dict[str, str]] = {
    'game_support': {
        'label': 'Game Support',
        'emoji': '🎮',
        'category_name': 'Game Support Tickets',
        'channel_prefix': 'game',
        'description': 'In-game support, ban appeals that are not server bans, data restore, and gameplay account issues.',
        'color': 'green',
    },
    'server_support': {
        'label': 'Server Support',
        'emoji': '🛡️',
        'category_name': 'Server Support Tickets',
        'channel_prefix': 'server',
        'description': 'Reports about user behavior inside the Discord server, moderation concerns, and community safety issues.',
        'color': 'blue',
    },
    'role_request': {
        'label': 'Role Request',
        'emoji': '🎨',
        'category_name': 'Role Request Tickets',
        'channel_prefix': 'role',
        'description': 'Requests for Content Creator and Artist roles, including portfolio links and proof of work.',
        'color': 'red',
    },
}


def get_guild_ticket_data(guild_id: int) -> dict[str, Any]:
    return ticket_store.setdefault(
        str(guild_id),
        {
            'panel_channel_id': 0,
            'log_channel_id': 0,
            'category_ids': {},
            'tickets': {},
        },
    )


def get_open_ticket_for_user(guild_id: int, user_id: int, ticket_type: str) -> Optional[dict[str, Any]]:
    guild_ticket_data = get_guild_ticket_data(guild_id)
    for channel_id, ticket_data in guild_ticket_data.get('tickets', {}).items():
        if (
            ticket_data.get('owner_id') == user_id
            and ticket_data.get('ticket_type') == ticket_type
            and ticket_data.get('status', 'open') == 'open'
        ):
            ticket_data['channel_id'] = int(channel_id)
            return ticket_data
    return None


def get_ticket_by_channel(channel_id: int) -> Optional[tuple[int, dict[str, Any]]]:
    channel_key = str(channel_id)
    for guild_id_text, guild_ticket_data in ticket_store.items():
        tickets = guild_ticket_data.get('tickets', {})
        if channel_key in tickets:
            return int(guild_id_text), tickets[channel_key]
    return None


def record_ticket(guild_id: int, channel_id: int, data: dict[str, Any]) -> None:
    guild_ticket_data = get_guild_ticket_data(guild_id)
    guild_ticket_data.setdefault('tickets', {})[str(channel_id)] = data
    save_ticket_store(ticket_store)


def update_ticket(guild_id: int, channel_id: int, **updates: Any) -> None:
    guild_ticket_data = get_guild_ticket_data(guild_id)
    ticket_data = guild_ticket_data.setdefault('tickets', {}).get(str(channel_id))
    if ticket_data is None:
        return
    ticket_data.update(updates)
    save_ticket_store(ticket_store)


def remove_ticket(guild_id: int, channel_id: int) -> None:
    guild_ticket_data = get_guild_ticket_data(guild_id)
    guild_ticket_data.setdefault('tickets', {}).pop(str(channel_id), None)
    save_ticket_store(ticket_store)


def get_ticket_log_channel(guild: discord.Guild) -> Optional[discord.TextChannel]:
    guild_ticket_data = get_guild_ticket_data(guild.id)
    configured_id = int(guild_ticket_data.get('log_channel_id', 0))
    if configured_id:
        channel = guild.get_channel(configured_id)
        if isinstance(channel, discord.TextChannel):
            return channel
    for name in ('ticket-logs', 'tickets-log', 'support-logs'):
        channel = discord.utils.get(guild.text_channels, name=name)
        if channel is not None:
            return channel
    return None


def get_ticket_transcript_channel(guild: discord.Guild) -> Optional[discord.TextChannel]:
    channel = guild.get_channel(TICKET_TRANSCRIPT_CHANNEL_ID)
    if isinstance(channel, discord.TextChannel):
        return channel
    return get_ticket_log_channel(guild)


async def ensure_ticket_category(guild: discord.Guild, ticket_type: str) -> discord.CategoryChannel:
    guild_ticket_data = get_guild_ticket_data(guild.id)
    category_ids = guild_ticket_data.setdefault('category_ids', {})
    configured_id = int(category_ids.get(ticket_type, 0))
    if configured_id:
        existing = guild.get_channel(configured_id)
        if isinstance(existing, discord.CategoryChannel):
            return existing
    category_name = TICKET_TYPES[ticket_type]['category_name']
    existing_category = discord.utils.get(guild.categories, name=category_name)
    if existing_category is not None:
        category_ids[ticket_type] = existing_category.id
        save_ticket_store(ticket_store)
        return existing_category
    category = await guild.create_category(category_name, reason='Set up ticket system categories')
    category_ids[ticket_type] = category.id
    save_ticket_store(ticket_store)
    return category


def get_staff_roles_for_tickets(guild: discord.Guild) -> list[discord.Role]:
    roles: list[discord.Role] = []
    for role_name in ROLE_HIERARCHY:
        role = discord.utils.get(guild.roles, name=role_name)
        if role is not None:
            roles.append(role)
    return roles


def build_ticket_channel_name(ticket_type: str, user: Union[discord.Member, discord.User]) -> str:
    prefix = TICKET_TYPES[ticket_type]['channel_prefix']
    safe_name = re.sub(r'[^a-z0-9-]', '-', user.name.lower()).strip('-') or 'user'
    return f'{prefix}-{safe_name}-{str(user.id)[-4:]}'


def build_ticket_intro_embed(guild: discord.Guild, ticket_type: str, creator: discord.Member, details: dict[str, str]) -> discord.Embed:
    ticket_meta = TICKET_TYPES[ticket_type]
    embed = discord.Embed(
        title=f"{ticket_meta['emoji']} {ticket_meta['label']} Ticket",
        description=ticket_meta['description'],
        color=EMBED_BLACK,
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(name='Opened By', value=f'{creator.mention} ({creator.id})', inline=False)
    embed.add_field(name='Issue Summary', value=truncate_field(details['summary']), inline=False)
    embed.add_field(name='Details', value=truncate_field(details['details']), inline=False)
    embed.add_field(name='Relevant User / Account', value=truncate_field(details['target']), inline=False)
    embed.add_field(name='Evidence / Links', value=truncate_field(details['evidence']), inline=False)
    embed.set_footer(text=f'{guild.name} • Ticket controls are below')
    return embed


async def create_ticket_transcript(channel: discord.TextChannel) -> discord.File:
    lines: list[str] = [f'Transcript for #{channel.name}', '']
    async for message in channel.history(limit=None, oldest_first=True):
        created_at = message.created_at.strftime('%Y-%m-%d %H:%M:%S UTC')
        content = message.clean_content or '[No text content]'
        attachment_text = ', '.join(attachment.url for attachment in message.attachments)
        if attachment_text:
            content = f'{content}\nAttachments: {attachment_text}'
        lines.append(f'[{created_at}] {message.author} ({message.author.id}): {content}')
    transcript_bytes = '\n'.join(lines).encode('utf-8')
    return discord.File(io.BytesIO(transcript_bytes), filename=f'{channel.name}-transcript.txt')


async def send_ticket_log(guild: discord.Guild, embed: discord.Embed, transcript: Optional[discord.File] = None) -> None:
    log_channel = get_ticket_transcript_channel(guild) if transcript is not None else get_ticket_log_channel(guild)
    if log_channel is None:
        await send_guild_log(guild, embed)
        return
    if transcript is not None:
        await log_channel.send(embed=embed, file=transcript)
        return
    await log_channel.send(embed=embed)


async def open_ticket_channel(guild: discord.Guild, creator: discord.Member, ticket_type: str, details: dict[str, str]) -> discord.TextChannel:
    existing_ticket = get_open_ticket_for_user(guild.id, creator.id, ticket_type)
    if existing_ticket is not None:
        existing_channel = guild.get_channel(int(existing_ticket['channel_id']))
        if isinstance(existing_channel, discord.TextChannel):
            raise ValueError(f'You already have an open {TICKET_TYPES[ticket_type]["label"]} ticket: {existing_channel.mention}')

    category = await ensure_ticket_category(guild, ticket_type)
    overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        creator: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True),
        guild.me or creator: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, manage_messages=True, read_message_history=True),
    }
    for role in get_staff_roles_for_tickets(guild):
        overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_messages=True)

    channel_name = build_ticket_channel_name(ticket_type, creator)
    channel = await guild.create_text_channel(channel_name, category=category, overwrites=overwrites, topic=f'{ticket_type}|{creator.id}|{creator.name}')
    ticket_record = {
        'ticket_type': ticket_type,
        'owner_id': creator.id,
        'owner_name': str(creator),
        'summary': details['summary'],
        'details': details['details'],
        'target': details['target'],
        'evidence': details['evidence'],
        'status': 'open',
        'claimed_by_id': 0,
        'created_at': datetime.utcnow().isoformat(),
    }
    record_ticket(guild.id, channel.id, ticket_record)

    intro_embed = build_ticket_intro_embed(guild, ticket_type, creator, details)
    control_view = TicketControlView()
    await channel.send(content=f'{creator.mention} <@&{get_staff_roles_for_tickets(guild)[0].id}>' if get_staff_roles_for_tickets(guild) else creator.mention, embed=intro_embed, view=control_view)

    log_embed = discord.Embed(
        title='Ticket Opened',
        color=intro_embed.color,
        timestamp=discord.utils.utcnow(),
    )
    log_embed.add_field(name='Ticket Type', value=TICKET_TYPES[ticket_type]['label'], inline=False)
    log_embed.add_field(name='Channel', value=channel.mention, inline=False)
    log_embed.add_field(name='Opened By', value=f'{creator} ({creator.id})', inline=False)
    log_embed.add_field(name='Summary', value=truncate_field(details['summary']), inline=False)
    await send_ticket_log(guild, log_embed)
    return channel


class TicketCreateModal(discord.ui.Modal):
    summary = discord.ui.TextInput(label='Short Summary', max_length=120, placeholder='Give staff a quick one-line summary.')
    details = discord.ui.TextInput(label='Detailed Description', style=discord.TextStyle.paragraph, max_length=1200, placeholder='Explain what happened, when it happened, and what help you need.')
    target = discord.ui.TextInput(label='Relevant User / Account / Role', max_length=120, required=False, placeholder='Username, account ID, or role requested.')
    evidence = discord.ui.TextInput(label='Evidence / Links', style=discord.TextStyle.paragraph, max_length=600, required=False, placeholder='Paste clips, screenshots, profile links, or extra proof here.')

    def __init__(self, ticket_type: str) -> None:
        super().__init__(title=f'{TICKET_TYPES[ticket_type]["label"]} Form')
        self.ticket_type = ticket_type

    async def on_submit(self, interaction: discord.Interaction[commands.Bot]) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message('Tickets can only be opened inside the server.', ephemeral=True)
            return
        details = {
            'summary': self.summary.value,
            'details': self.details.value,
            'target': self.target.value or 'Not provided',
            'evidence': self.evidence.value or 'Not provided',
        }
        try:
            channel = await open_ticket_channel(interaction.guild, interaction.user, self.ticket_type, details)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        except discord.Forbidden:
            await interaction.response.send_message('I do not have permission to create ticket channels right now.', ephemeral=True)
            return
        await interaction.response.send_message(f'Your ticket has been created: {channel.mention}', ephemeral=True)


class TicketPanelView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label='Game Support', style=discord.ButtonStyle.success, custom_id='ticketpanel_game_support')
    async def game_support(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        await interaction.response.send_modal(TicketCreateModal('game_support'))

    @discord.ui.button(label='Server Support', style=discord.ButtonStyle.primary, custom_id='ticketpanel_server_support')
    async def server_support(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        await interaction.response.send_modal(TicketCreateModal('server_support'))

    @discord.ui.button(label='Role Request', style=discord.ButtonStyle.danger, custom_id='ticketpanel_role_request')
    async def role_request(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        await interaction.response.send_modal(TicketCreateModal('role_request'))


class TicketControlView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    def sync_claim_button(self, claimed_by_id: int) -> None:
        claim_button = discord.utils.get(self.children, custom_id='ticket_claim')
        if isinstance(claim_button, discord.ui.Button):
            claim_button.label = 'Unclaim' if claimed_by_id else 'Claim'
            claim_button.style = discord.ButtonStyle.secondary if claimed_by_id else discord.ButtonStyle.success

    @discord.ui.button(label='Claim', style=discord.ButtonStyle.success, custom_id='ticket_claim')
    async def claim(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member) or not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message('This control only works inside a server ticket.', ephemeral=True)
            return
        ticket_entry = get_ticket_by_channel(interaction.channel.id)
        if ticket_entry is None:
            await interaction.response.send_message('This channel is not registered as a ticket.', ephemeral=True)
            return
        if not is_mod_or_admin_member(interaction.user, interaction.guild):
            await interaction.response.send_message('Only staff can claim tickets.', ephemeral=True)
            return
        guild_id, ticket_data = ticket_entry
        claimed_by_id = int(ticket_data.get('claimed_by_id', 0))
        if claimed_by_id == interaction.user.id:
            update_ticket(guild_id, interaction.channel.id, claimed_by_id=0, claimed_by_name='')
            self.sync_claim_button(0)
            await interaction.response.edit_message(view=self)
            await interaction.followup.send(f'{interaction.user.mention} unclaimed this ticket.')
            return
        if claimed_by_id:
            claimed_by_name = ticket_data.get('claimed_by_name', 'Another staff member')
            await interaction.response.send_message(f'This ticket is already claimed by {claimed_by_name}.', ephemeral=True)
            return
        update_ticket(guild_id, interaction.channel.id, claimed_by_id=interaction.user.id, claimed_by_name=str(interaction.user))
        self.sync_claim_button(interaction.user.id)
        await interaction.response.edit_message(view=self)
        await interaction.followup.send(f'{interaction.user.mention} claimed this ticket.')

    @discord.ui.button(label='Transcript', style=discord.ButtonStyle.primary, custom_id='ticket_transcript')
    async def transcript(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        if interaction.guild is None or not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message('This control only works inside a server ticket.', ephemeral=True)
            return
        ticket_entry = get_ticket_by_channel(interaction.channel.id)
        if ticket_entry is None:
            await interaction.response.send_message('This channel is not registered as a ticket.', ephemeral=True)
            return
        if not isinstance(interaction.user, discord.Member) or not is_mod_or_admin_member(interaction.user, interaction.guild):
            await interaction.response.send_message('Only staff can generate transcripts from the button.', ephemeral=True)
            return
        transcript = await create_ticket_transcript(interaction.channel)
        transcript_channel = get_ticket_transcript_channel(interaction.guild)
        if transcript_channel is None:
            await interaction.response.send_message('No transcript channel is available right now.', ephemeral=True)
            return
        embed = discord.Embed(title='Ticket Transcript Generated', color=EMBED_BLACK, timestamp=discord.utils.utcnow())
        embed.add_field(name='Ticket', value=interaction.channel.mention, inline=False)
        embed.add_field(name='Generated By', value=f'{interaction.user} ({interaction.user.id})', inline=False)
        await interaction.response.send_message(f'Transcript sent to {transcript_channel.mention}.', ephemeral=True)
        await transcript_channel.send(embed=embed, file=transcript)

    @discord.ui.button(label='Close', style=discord.ButtonStyle.danger, custom_id='ticket_close')
    async def close(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        if interaction.guild is None or not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message('This control only works inside a server ticket.', ephemeral=True)
            return
        ticket_entry = get_ticket_by_channel(interaction.channel.id)
        if ticket_entry is None:
            await interaction.response.send_message('This channel is not registered as a ticket.', ephemeral=True)
            return
        guild_id, ticket_data = ticket_entry
        owner_id = int(ticket_data.get('owner_id', 0))
        can_close = isinstance(interaction.user, discord.Member) and (
            interaction.user.id == owner_id or is_mod_or_admin_member(interaction.user, interaction.guild)
        )
        if not can_close:
            await interaction.response.send_message('Only the ticket opener or staff can close this ticket.', ephemeral=True)
            return
        await interaction.response.send_message('Closing ticket and saving transcript...', ephemeral=True)
        transcript = await create_ticket_transcript(interaction.channel)
        update_ticket(guild_id, interaction.channel.id, status='closed', closed_by_id=interaction.user.id, closed_by_name=str(interaction.user), closed_at=datetime.utcnow().isoformat())
        log_embed = discord.Embed(title='Ticket Closed', color=EMBED_BLACK, timestamp=discord.utils.utcnow())
        log_embed.add_field(name='Channel', value=f'#{interaction.channel.name}', inline=False)
        log_embed.add_field(name='Closed By', value=f'{interaction.user} ({interaction.user.id})', inline=False)
        log_embed.add_field(name='Ticket Type', value=TICKET_TYPES[ticket_data["ticket_type"]]['label'], inline=False)
        log_embed.add_field(name='Owner', value=f'{ticket_data.get("owner_name", "Unknown")} ({owner_id})', inline=False)
        await send_ticket_log(interaction.guild, log_embed, transcript=transcript)
        remove_ticket(guild_id, interaction.channel.id)
        await interaction.channel.delete(reason=f'Ticket closed by {interaction.user}')


class RobloxVerificationModal(discord.ui.Modal):
    roblox_username = discord.ui.TextInput(
        label='Roblox Username',
        max_length=20,
        placeholder='Enter your Roblox username exactly',
    )

    def __init__(self) -> None:
        super().__init__(title='Springlocked! Verification')

    async def on_submit(self, interaction: discord.Interaction[commands.Bot]) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message('Verification can only be completed inside the server.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            roblox_user = await resolve_roblox_user(self.roblox_username.value)
            if roblox_user is None:
                await interaction.followup.send(
                    embed=build_verification_status_embed(
                        'Verification Failed',
                        'That Roblox username could not be found. Double-check the spelling and try again.',
                    ),
                    ephemeral=True,
                )
                return
            membership = await check_roblox_group_membership(int(roblox_user['id']))
            if membership is None:
                await interaction.followup.send(
                    embed=build_verification_status_embed(
                        'Verification Denied',
                        'You must join the official Springlocked! Roblox group before you can verify here.',
                    ),
                    ephemeral=True,
                )
                return
            missing_roles = [role_id for role_id in VERIFICATION_ROLE_IDS if interaction.guild.get_role(role_id) is None]
            if missing_roles:
                await interaction.followup.send(
                    embed=build_verification_status_embed(
                        'Verification Blocked',
                        'One or more verification roles are missing on this server. Please contact staff.',
                    ),
                    ephemeral=True,
                )
                return
            roles_to_add = [
                cast(discord.Role, interaction.guild.get_role(role_id))
                for role_id in VERIFICATION_ROLE_IDS
                if cast(discord.Role, interaction.guild.get_role(role_id)) not in interaction.user.roles
            ]
            if roles_to_add:
                await interaction.user.add_roles(*roles_to_add, reason=f'Roblox verification completed for {roblox_user["name"]}')
            membership_role = cast(dict[str, Any], membership.get('role', {}))
            synced_nickname = build_roblox_nickname(str(roblox_user['displayName']), str(roblox_user['name']))
            nickname_synced = False
            try:
                await interaction.user.edit(nick=synced_nickname, reason=f'Roblox verification completed for {roblox_user["name"]}')
                nickname_synced = True
            except discord.Forbidden:
                nickname_synced = False
            await log_moderation_action(
                interaction.guild,
                'Roblox Verification Completed',
                interaction.user,
                interaction.user,
                (
                    f'Linked Discord member to Roblox user `{roblox_user["name"]}` ({roblox_user["id"]}) '
                    f'with group role `{membership_role.get("name", "Unknown")}`. '
                    f'Nickname sync: {"applied" if nickname_synced else "skipped"} as `{synced_nickname}`.'
                ),
                interaction.channel,
            )
            await interaction.followup.send(
                embed=build_verification_status_embed(
                    'Verification Complete',
                    (
                        f'Welcome in, **{interaction.user.display_name}**.\n\n'
                        f'Roblox account: **{roblox_user["displayName"]}** (`@{roblox_user["name"]}`)\n'
                        f'Group role: **{membership_role.get("name", "Member")}**\n'
                        f'Nickname: **{synced_nickname}** {"(applied)" if nickname_synced else "(could not update automatically)"}\n\n'
                        'Your access roles have been granted successfully.'
                    ),
                ),
                ephemeral=True,
            )
        except discord.Forbidden:
            await interaction.followup.send(
                embed=build_verification_status_embed(
                    'Verification Blocked',
                    'I do not have permission to assign the verification roles. Please contact staff.',
                ),
                ephemeral=True,
            )
        except Exception as exc:
            await interaction.followup.send(
                embed=build_verification_status_embed(
                    'Verification Error',
                    f'The verification service hit an error: {truncate_field(str(exc), 350)}',
                ),
                ephemeral=True,
            )


class VerificationPanelView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label='Verify', style=discord.ButtonStyle.success, custom_id='verification_begin')
    async def verify(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        await interaction.response.send_modal(RobloxVerificationModal())


def chunk_lines(lines: list[str], size: int = 10) -> list[list[str]]:
    return [lines[index:index + size] for index in range(0, len(lines), size)]


class ListPaginationView(discord.ui.View):
    def __init__(self, embeds: list[discord.Embed], requester_id: int) -> None:
        super().__init__(timeout=180)
        self.embeds = embeds
        self.requester_id = requester_id
        self.index = 0
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.previous_page.disabled = self.index <= 0
        self.next_page.disabled = self.index >= len(self.embeds) - 1

    async def _move(self, interaction: discord.Interaction[commands.Bot], delta: int) -> None:
        if interaction.user is None or interaction.user.id != self.requester_id:
            await interaction.response.send_message('Only the user who ran this command can flip these pages.', ephemeral=True)
            return
        self.index += delta
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.embeds[self.index], view=self)

    @discord.ui.button(label='Previous', style=discord.ButtonStyle.secondary)
    async def previous_page(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        await self._move(interaction, -1)

    @discord.ui.button(label='Next', style=discord.ButtonStyle.secondary)
    async def next_page(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        await self._move(interaction, 1)


async def send_paginated_embeds(ctx: CommandContext, embeds: list[discord.Embed]) -> None:
    if not embeds:
        return
    author_id = getattr(ctx.author, 'id', 0)
    if len(embeds) == 1:
        await ctx.send(embed=embeds[0])
        return
    await ctx.send(embed=embeds[0], view=ListPaginationView(embeds, author_id))


async def ensure_muted_role(guild: discord.Guild) -> discord.Role:
    role = discord.utils.get(guild.roles, name='Muted')
    if role is not None:
        return role
    role = await guild.create_role(name='Muted', permissions=discord.Permissions.none(), reason='Create mute role')
    for channel in guild.channels:
        await channel.set_permissions(role, send_messages=False, add_reactions=False)
    return role


def build_ban_list_embeds(guild: discord.Guild, entries: list[str]) -> list[discord.Embed]:
    chunks = chunk_lines(entries, size=10)
    embeds: list[discord.Embed] = []
    total_pages = len(chunks)
    for page_number, chunk in enumerate(chunks, start=1):
        embed = discord.Embed(
            title=f'{guild.name} Ban List',
            description='\n'.join(chunk),
            color=EMBED_BLACK,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_footer(text=f'Page {page_number}/{total_pages} • {len(entries)} banned user(s)')
        embeds.append(embed)
    return embeds


def build_muted_list_embeds(guild: discord.Guild, entries: list[str]) -> list[discord.Embed]:
    chunks = chunk_lines(entries, size=10)
    embeds: list[discord.Embed] = []
    total_pages = len(chunks)
    for page_number, chunk in enumerate(chunks, start=1):
        embed = discord.Embed(
            title=f'{guild.name} Muted Members',
            description='\n'.join(chunk),
            color=EMBED_BLACK,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_footer(text=f'Page {page_number}/{total_pages} • {len(entries)} muted member(s)')
        embeds.append(embed)
    return embeds


async def apply_ip_profile_to_member(guild: discord.Guild, member: discord.Member, profile_key: str, profile: dict[str, Any]) -> None:
    profile_warnings = cast(list[dict[str, str]], profile.get('warnings', []))
    synced_members = cast(list[str], profile.get('synced_warn_members', []))
    member_key = str(member.id)

    if member_key not in synced_members:
        for warning in profile_warnings:
            append_warning_entry(
                guild.id,
                member.id,
                warning.get('moderator', 'IP Profile'),
                f"[IP Profile: {profile_key}] {warning.get('reason', 'No reason provided')}",
            )
        synced_members.append(member_key)
        save_ip_store(ip_store)

    sanctions = cast(dict[str, dict[str, Any]], profile.get('sanctions', {}))
    ban_data = sanctions.get('ban', {'active': False})
    if ban_data.get('active'):
        reason = f"[IP Profile: {profile_key}] {ban_data.get('reason', 'No reason provided')}"
        await member.ban(reason=reason, delete_message_days=1)
        await log_moderation_action(guild, 'IP Ban Auto-Enforcement', bot.user or member, member, reason)
        return

    kick_data = sanctions.get('kick', {'active': False})
    if kick_data.get('active'):
        reason = f"[IP Profile: {profile_key}] {kick_data.get('reason', 'No reason provided')}"
        await member.kick(reason=reason)
        await log_moderation_action(guild, 'IP Kick Auto-Enforcement', bot.user or member, member, reason)
        return

    mute_data = sanctions.get('mute', {'active': False})
    if mute_data.get('active'):
        role = await ensure_muted_role(guild)
        if role not in member.roles:
            await member.add_roles(role, reason=f"[IP Profile: {profile_key}] {mute_data.get('reason', 'No reason provided')}")
            await log_moderation_action(
                guild,
                'IP Mute Auto-Enforcement',
                bot.user or member,
                member,
                f"[IP Profile: {profile_key}] {mute_data.get('reason', 'No reason provided')}",
            )

    timeout_data = sanctions.get('timeout', {'active': False})
    if timeout_data.get('active'):
        minutes = int(timeout_data.get('minutes', 15))
        reason = f"[IP Profile: {profile_key}] {timeout_data.get('reason', 'No reason provided')}"
        until = discord.utils.utcnow() + timedelta(minutes=minutes)
        await member.timeout(until, reason=reason)
        await log_moderation_action(
            guild,
            'IP Timeout Auto-Enforcement',
            bot.user or member,
            member,
            reason,
            extra=[('Duration', f'{minutes} minute(s)')],
        )


async def apply_ip_action_to_linked_members(
    guild: discord.Guild,
    profile_key: str,
    profile: dict[str, Any],
    action: str,
    reason: str,
    moderator: discord.Member,
    *,
    minutes: int = 15,
) -> list[str]:
    impacted: list[str] = []
    for member_id_text in cast(list[str], profile.get('members', [])):
        member = guild.get_member(int(member_id_text))
        if member is None:
            continue
        impacted.append(str(member))
        if action == 'warn':
            append_warning_entry(guild.id, member.id, str(moderator), f"[IP Profile: {profile_key}] {reason}")
        elif action == 'mute':
            role = await ensure_muted_role(guild)
            if role not in member.roles:
                await member.add_roles(role, reason=f"[IP Profile: {profile_key}] {reason}")
        elif action == 'timeout':
            until = discord.utils.utcnow() + timedelta(minutes=minutes)
            await member.timeout(until, reason=f"[IP Profile: {profile_key}] {reason}")
        elif action == 'kick':
            await member.kick(reason=f"[IP Profile: {profile_key}] {reason}")
        elif action == 'ban':
            await member.ban(reason=f"[IP Profile: {profile_key}] {reason}", delete_message_days=1)
    return impacted


def channel_display_name(channel: object) -> str:
    if channel is None:
        return 'DM'
    mention = getattr(channel, 'mention', None)
    if isinstance(mention, str):
        return mention
    name = getattr(channel, 'name', 'Unknown Channel')
    return f'#{name}'


def supports_purge(channel: object) -> bool:
    return channel is not None and hasattr(channel, 'purge')


def resolve_log_channel(guild: Optional[discord.Guild]) -> Optional[LogChannel]:
    if guild is None:
        return None
    if LOG_CHANNEL_ID:
        channel = guild.get_channel(LOG_CHANNEL_ID)
        if isinstance(channel, (discord.TextChannel, discord.Thread)):
            return channel
    for channel_name in LOG_CHANNEL_NAMES:
        channel = discord.utils.get(guild.text_channels, name=channel_name)
        if channel is not None:
            return channel
    return None


def resolve_moderation_log_channel(guild: Optional[discord.Guild]) -> Optional[LogChannel]:
    if guild is None:
        return None
    channel = guild.get_channel(MODERATION_LOG_CHANNEL_ID)
    if isinstance(channel, (discord.TextChannel, discord.Thread)):
        return channel
    return resolve_log_channel(guild)


def truncate_field(value: str, limit: int = 1024) -> str:
    if not value:
        return 'No content'
    return value if len(value) <= limit else value[: limit - 3] + '...'


def parse_case_details(raw: str, *, default_length: str) -> dict[str, str]:
    parts = [part.strip() for part in raw.split('|')]
    while len(parts) < 4:
        parts.append('')
    reason = parts[0] or 'No reason provided'
    rule_broken = parts[1] or 'Not specified'
    evidence = parts[2] or 'No evidence provided'
    action_length = parts[3] or default_length
    return {
        'reason': reason,
        'rule_broken': rule_broken,
        'evidence': evidence,
        'length': action_length,
    }


def build_action_embed(
    guild: discord.Guild,
    action_name: str,
    member: Union[discord.Member, discord.User],
    moderator: Union[discord.Member, discord.User],
    details: dict[str, str],
) -> discord.Embed:
    embed = discord.Embed(
        title=f'{action_name} Record',
        color=EMBED_BLACK,
        timestamp=discord.utils.utcnow(),
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
        embed.url = guild.icon.url
    embed.add_field(name='Username', value=str(member), inline=False)
    embed.add_field(name='User ID', value=str(member.id), inline=False)
    embed.add_field(name='Reason', value=truncate_field(details['reason']), inline=False)
    embed.add_field(name='Rule Broken', value=truncate_field(details['rule_broken']), inline=False)
    embed.add_field(name='Evidence', value=truncate_field(details['evidence']), inline=False)
    embed.add_field(name=f'{action_name} Length', value=details['length'], inline=False)
    embed.add_field(name=f'{action_name} By', value=f'{moderator} ({moderator.id})', inline=False)
    embed.add_field(name='Date', value=discord.utils.format_dt(discord.utils.utcnow(), style='F'), inline=False)
    embed.set_footer(text=f'{guild.name} • Moderation Action Logged')
    return embed


async def safe_delete_command_message(ctx: CommandContext) -> None:
    try:
        await ctx.message.delete()
    except discord.HTTPException:
        pass


def format_roles(roles: list[discord.Role]) -> str:
    filtered = [role.mention for role in roles if role.name != '@everyone']
    return ', '.join(filtered) if filtered else 'No roles'


def format_key_permissions(member: discord.Member) -> str:
    permissions = member.guild_permissions
    labels: list[str] = []
    if permissions.administrator:
        labels.append('Administrator')
    if permissions.manage_guild:
        labels.append('Manage Server')
    if permissions.manage_roles:
        labels.append('Manage Roles')
    if permissions.manage_channels:
        labels.append('Manage Channels')
    if permissions.manage_messages:
        labels.append('Manage Messages')
    if permissions.kick_members:
        labels.append('Kick Members')
    if permissions.ban_members:
        labels.append('Ban Members')
    if permissions.moderate_members:
        labels.append('Timeout Members')
    if not labels:
        return 'No elevated permissions'
    return ', '.join(labels[:6])


def build_whois_embed(guild: discord.Guild, member: discord.Member) -> discord.Embed:
    role_mentions = [role.mention for role in reversed(member.roles) if role.name != '@everyone']
    roles_value = ', '.join(role_mentions) if role_mentions else 'None'
    roles_value = truncate_field(roles_value, 1024)
    joined_value = discord.utils.format_dt(member.joined_at, style='F') if member.joined_at else 'Unknown'
    created_value = discord.utils.format_dt(member.created_at, style='F')
    boost_value = discord.utils.format_dt(member.premium_since, style='F') if member.premium_since else 'Not boosting'
    highest_role = member.top_role.mention if member.top_role.name != '@everyone' else '@everyone'
    embed = discord.Embed(
        title=f'Whois - {member}',
        color=EMBED_BLACK,
        timestamp=discord.utils.utcnow(),
    )
    embed.set_author(name=guild.name, icon_url=guild.icon.url if guild.icon else None)
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name='User', value=f'{member.mention}\n`{member}`', inline=True)
    embed.add_field(name='ID', value=f'`{member.id}`', inline=True)
    embed.add_field(name='Nickname', value=member.nick or 'None', inline=True)
    embed.add_field(name='Account Created', value=created_value, inline=False)
    embed.add_field(name='Joined Server', value=joined_value, inline=False)
    embed.add_field(name='Boosting Since', value=boost_value, inline=False)
    embed.add_field(name='Highest Role', value=highest_role, inline=True)
    embed.add_field(name='Key Permissions', value=truncate_field(format_key_permissions(member), 1024), inline=True)
    embed.add_field(name='Bot Account', value='Yes' if member.bot else 'No', inline=True)
    embed.add_field(name=f'Roles [{len(role_mentions)}]', value=roles_value, inline=False)
    embed.set_footer(text='Springlocked! • Whois')
    return embed


async def resolve_roblox_user(username: str) -> Optional[dict[str, Any]]:
    cleaned_username = username.strip()
    if not cleaned_username:
        return None
    payload = {'usernames': [cleaned_username], 'excludeBannedUsers': False}
    async with aiohttp.ClientSession() as session:
        async with session.post('https://users.roblox.com/v1/usernames/users', json=payload, timeout=15) as response:
            if response.status != 200:
                raise RuntimeError(f'Roblox username lookup failed with status {response.status}.')
            data = cast(dict[str, Any], await response.json())
    users = cast(list[dict[str, Any]], data.get('data', []))
    return users[0] if users else None


async def check_roblox_group_membership(roblox_user_id: int) -> Optional[dict[str, Any]]:
    async with aiohttp.ClientSession() as session:
        url = f'https://groups.roblox.com/v2/users/{roblox_user_id}/groups/roles'
        async with session.get(url, timeout=15) as response:
            if response.status != 200:
                raise RuntimeError(f'Roblox group lookup failed with status {response.status}.')
            data = cast(dict[str, Any], await response.json())
    memberships = cast(list[dict[str, Any]], data.get('data', []))
    for membership in memberships:
        group = cast(dict[str, Any], membership.get('group', {}))
        if int(group.get('id', 0)) == ROBLOX_GROUP_ID:
            return membership
    return None


def build_verification_panel_embed(guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        title='🔐 Server Verification Required',
        description=(
            f'Welcome to **{guild.name}**!\n\n'
            'To gain full access to the server, you must complete a quick verification step. '
            'This helps us keep the community safe and free from bots or unwanted activity.\n\n'
            '**📋 How to verify:**\n\n'
            '> ✅ Click the **Verify** button below\n'
            '> 🔒 Complete the verification process\n'
            '> 🎉 You’ll instantly unlock full access\n\n'
            '**⚠️ Important:**\n\n'
            '* Do **not** share your personal information with anyone\n'
            '* Verification usually takes **less than 10 seconds**\n'
            '* If something doesn’t work, contact a staff member\n\n'
            '**🚀 Ready to join us?**\n'
            'Click the button below and get verified now!\n\n'
            '━━━━━━━━━━━━━━━━━━\n'
            '*Secure • Fast • Automatic*'
        ),
        color=EMBED_BLACK,
        timestamp=discord.utils.utcnow(),
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text='Springlocked! Verification Gateway')
    return embed


def build_verification_status_embed(title: str, description: str) -> discord.Embed:
    embed = discord.Embed(title=title, description=description, color=EMBED_BLACK, timestamp=discord.utils.utcnow())
    embed.set_footer(text='Springlocked! Verification Gateway')
    return embed


def build_roblox_nickname(roblox_display_name: str, roblox_username: str) -> str:
    nickname = f'{roblox_display_name} (@{roblox_username})'
    return nickname[:32]


def format_voice_state(state: discord.VoiceState) -> str:
    parts: list[str] = []
    if state.channel:
        parts.append(f'Channel: {state.channel.mention}')
    parts.append(f'Mute: {state.mute}')
    parts.append(f'Deaf: {state.deaf}')
    parts.append(f'Self Mute: {state.self_mute}')
    parts.append(f'Self Deaf: {state.self_deaf}')
    parts.append(f'Streaming: {state.self_stream}')
    parts.append(f'Video: {state.self_video}')
    return '\n'.join(parts)


def describe_channel(channel: object) -> str:
    name = getattr(channel, 'name', 'Unknown')
    channel_type = getattr(channel, 'type', 'unknown')
    return f'{name} ({channel_type})'


def describe_message_reason(message: discord.Message) -> str:
    reasons: list[str] = []
    if LINK_PATTERN.search(message.content):
        reasons.append('Contains Link')
    if message.attachments:
        reasons.append('Contains Attachment')
    if message.stickers:
        reasons.append('Contains Sticker')
    if not reasons:
        reasons.append('Manual Review Recommended')
    return ', '.join(reasons)


async def send_guild_log(guild: Optional[discord.Guild], embed: discord.Embed) -> None:
    log_channel = resolve_log_channel(guild)
    if log_channel is None:
        return
    await log_channel.send(embed=embed)


async def log_moderation_action(
    guild: Optional[discord.Guild],
    action: str,
    moderator: Union[discord.Member, discord.User],
    target: Union[discord.Member, discord.User, str],
    reason: str,
    channel: Optional[object] = None,
    extra: Optional[list[tuple[str, str]]] = None,
) -> None:
    log_channel = resolve_moderation_log_channel(guild)
    if log_channel is None:
        return
    display_action, _ = MOD_LOG_STYLES.get(action, (action, EMBED_BLACK))
    embed = discord.Embed(
        title=display_action,
        description=f'Logged {discord.utils.format_dt(discord.utils.utcnow(), style="R")}',
        color=EMBED_BLACK,
        timestamp=discord.utils.utcnow(),
    )
    if guild is not None:
        if guild.icon:
            embed.set_author(name='Springlocked! Moderation Console', icon_url=guild.icon.url)
            embed.set_thumbnail(url=guild.icon.url)
        else:
            embed.set_author(name='Springlocked! Moderation Console')
    actor_value = f'{moderator.mention}\n`{moderator}`\nID: `{moderator.id}`' if isinstance(moderator, discord.Member) else f'`{moderator}`\nID: `{moderator.id}`'
    embed.add_field(name='Actioned By', value=actor_value, inline=True)
    if isinstance(target, (discord.Member, discord.User)):
        target_value = f'{getattr(target, "mention", str(target))}\n`{target}`\nID: `{target.id}`'
    else:
        target_value = truncate_field(str(target), 300)
    embed.add_field(name='Target Record', value=target_value, inline=True)
    embed.add_field(name='Source', value=channel_display_name(channel) if channel is not None else 'System process', inline=True)
    embed.add_field(name='Case Notes', value=truncate_field(reason), inline=False)
    if channel is not None:
        channel_id = getattr(channel, 'id', None)
        if channel_id is not None:
            embed.add_field(name='Channel Context', value=f'{channel_display_name(channel)}\nID: `{channel_id}`', inline=False)
    if extra:
        for key, value in extra:
            embed.add_field(name=key, value=truncate_field(value), inline=False)
    guild_name = guild.name if guild is not None else 'Springlocked!'
    embed.set_footer(text=f'{guild_name} • Secure Moderation Journal')
    await log_channel.send(embed=embed)


ChannelTarget = Union[
    discord.TextChannel,
    discord.VoiceChannel,
    discord.CategoryChannel,
    discord.StageChannel,
    discord.ForumChannel,
]

MOD_LOG_STYLES: dict[str, tuple[str, discord.Color]] = {
    'Warn': ('Case Warning', discord.Color.gold()),
    'Delete Warn': ('Warning Entry Removed', discord.Color.orange()),
    'Clear Warns': ('Warning History Cleared', discord.Color.orange()),
    'Mute': ('Communication Lock Applied', discord.Color.orange()),
    'Unmute': ('Communication Lock Lifted', discord.Color.green()),
    'Timeout': ('Timed Restriction Applied', discord.Color.orange()),
    'Untimeout': ('Timed Restriction Cleared', discord.Color.green()),
    'Kick': ('Server Removal Executed', discord.Color.red()),
    'Ban': ('Server Ban Executed', discord.Color.dark_red()),
    'Unban': ('Server Ban Revoked', discord.Color.green()),
    'Softban': ('Softban Cycle Executed', discord.Color.red()),
    'Ban Registry Sync': ('Ban Registry Updated', discord.Color.dark_red()),
    'Ban Registry Release': ('Ban Registry Released', discord.Color.green()),
    'Ban Registry Reviewed': ('Ban Registry Reviewed', discord.Color.blurple()),
    'Muted Registry Reviewed': ('Muted Registry Reviewed', discord.Color.blurple()),
    'Lock Channel': ('Channel Lockdown Applied', discord.Color.orange()),
    'Unlock Channel': ('Channel Lockdown Lifted', discord.Color.green()),
    'Slowmode': ('Channel Rate Limit Updated', discord.Color.blurple()),
    'Nickname Change': ('Identity Override Applied', discord.Color.blurple()),
    'Nickname Reset': ('Identity Override Cleared', discord.Color.green()),
    'Create Channel': ('Channel Provisioned', discord.Color.green()),
    'Delete Channel': ('Channel Decommissioned', discord.Color.red()),
    'Rename Channel': ('Channel Identity Updated', discord.Color.blurple()),
    'Announcement': ('Announcement Dispatched', discord.Color.brand_green()),
    'Ticket System Setup': ('Ticket System Deployed', discord.Color.teal()),
    'Verification Panel Deployed': ('Verification Panel Deployed', discord.Color.teal()),
    'Ticket Transcript': ('Ticket Transcript Exported', discord.Color.blurple()),
    'Ticket Access Granted': ('Ticket Access Granted', discord.Color.green()),
    'Ticket Access Revoked': ('Ticket Access Revoked', discord.Color.orange()),
    'IP Link': ('Profile Link Registered', discord.Color.teal()),
    'IP Warn': ('Profile Warning Mirrored', discord.Color.gold()),
    'IP Mute': ('Profile Mute Mirrored', discord.Color.orange()),
    'IP Timeout': ('Profile Timeout Mirrored', discord.Color.orange()),
    'IP Timeout Auto-Enforcement': ('Profile Timeout Auto-Enforced', discord.Color.orange()),
    'IP Kick': ('Profile Kick Mirrored', discord.Color.red()),
    'IP Ban': ('Profile Ban Mirrored', discord.Color.dark_red()),
    'IP Ban Auto-Enforcement': ('Profile Ban Auto-Enforced', discord.Color.dark_red()),
    'IP Kick Auto-Enforcement': ('Profile Kick Auto-Enforced', discord.Color.red()),
    'IP Enforcement Blocked': ('Profile Enforcement Blocked', discord.Color.orange()),
    'IP Enforcement Fault': ('Profile Enforcement Fault', discord.Color.red()),
    'Bot Lifecycle Restart': ('Bot Lifecycle Restarted', discord.Color.blurple()),
    'Roblox Verification Completed': ('Roblox Verification Completed', discord.Color.green()),
}

COMMAND_GUIDE = {
    'ping': {
        'syntax': 'S!ping',
        'summary': 'Checks whether the bot is online and shows current latency.',
        'details': 'Useful for quick connection checks or confirming the bot is responding normally.',
        'permission': 'Everyone',
        'slash': '/ping',
    },
    'roleinfo': {
        'syntax': 'S!roleinfo [@member]',
        'summary': 'Shows the configured staff priority for you or the mentioned member.',
        'details': 'Reads the configured hierarchy order: Junior Mod, Moderator, Senior Mod, Head Mod, Administrator.',
        'permission': 'Staff only',
        'slash': '/roleinfo member:<member>',
    },
    'whois': {
        'syntax': 'S!whois [@member]',
        'summary': 'Shows detailed information about you or the mentioned member.',
        'details': 'Dyno-style member lookup with account creation, join date, nickname, roles, boosting status, and key permissions.',
        'permission': 'Everyone',
    },
    'kick': {
        'syntax': 'S!kick @member [reason]',
        'summary': 'Removes a member from the server.',
        'details': 'Only works if your role priority is high enough to manage the target member.',
        'permission': 'Staff only',
    },
    'ban': {
        'syntax': 'S!ban @member [reason]',
        'summary': 'Bans a member from the server.',
        'details': 'Uses the same hierarchy safety check as other punishments and removes one day of message history.',
        'permission': 'Staff only',
    },
    'permban': {
        'syntax': 'S!permban @member [reason]',
        'summary': 'Alias for a permanent ban.',
        'details': 'Matches the normal ban command but is clearer during moderation use.',
        'permission': 'Staff only',
    },
    'tempban': {
        'syntax': 'S!tempban @member <days> [reason]',
        'summary': 'Bans a member temporarily for up to 180 days.',
        'details': 'Stores the expiry and automatically unbans the user when the duration ends.',
        'permission': 'Staff only',
    },
    'unban': {
        'syntax': 'S!unban <user_id|username#discriminator>',
        'summary': 'Unbans a user from the server.',
        'details': 'Searches the server ban list and removes the matching user if found.',
        'permission': 'Staff only',
    },
    'mute': {
        'syntax': 'S!mute @member [reason]',
        'summary': 'Adds the Muted role to a member.',
        'details': 'Creates the Muted role automatically if it does not already exist, then updates channel permissions.',
        'permission': 'Staff only',
    },
    'unmute': {
        'syntax': 'S!unmute @member',
        'summary': 'Removes the Muted role from a member.',
        'details': 'Requires the Muted role to exist in the server.',
        'permission': 'Staff only',
    },
    'clear': {
        'syntax': 'S!clear [amount]',
        'summary': 'Bulk deletes recent messages.',
        'details': 'Accepts between 1 and 100 messages. There is also a slash version for the same action.',
        'permission': 'Staff only',
        'slash': '/clear amount:<1-100>',
    },
    'timeout': {
        'syntax': 'S!timeout @member [minutes] [reason]',
        'summary': 'Temporarily restricts a member from chatting.',
        'details': 'Minutes must be between 1 and 1440, and role hierarchy is checked before applying the timeout.',
        'permission': 'Staff only',
    },
    'untimeout': {
        'syntax': 'S!untimeout @member [reason]',
        'summary': 'Removes an active timeout from a member.',
        'details': 'Clears Discord timeout restrictions immediately with moderation logging.',
        'permission': 'Staff only',
    },
    'warn': {
        'syntax': 'S!warn @member [reason]',
        'summary': 'Adds a warning entry to the member history.',
        'details': 'Warnings are stored in the bot warning file and can be viewed later with the warns command.',
        'permission': 'Staff only',
        'slash': '/warn member:<member> reason:<reason>',
    },
    'warns': {
        'syntax': 'S!warns @member',
        'summary': 'Shows recent warning history for a member.',
        'details': 'Displays up to the latest 10 warning entries saved for that member.',
        'permission': 'Staff only',
        'slash': '/warns member:<member>',
    },
    'banslist': {
        'syntax': 'S!banslist',
        'summary': 'Shows the current ban list for the server.',
        'details': 'Paginates the ban list automatically if there are too many banned users for one message.',
        'permission': 'Staff only',
    },
    'mutedlists': {
        'syntax': 'S!mutedlists',
        'summary': 'Shows everyone who currently has the Muted role.',
        'details': 'Paginates the muted member list automatically when needed.',
        'permission': 'Staff only',
    },
    'clearwarns': {
        'syntax': 'S!clearwarns @member',
        'summary': 'Deletes all saved warnings for a member.',
        'details': 'Use this after resolving a case or clearing a record.',
        'permission': 'Staff only',
    },
    'delwarn': {
        'syntax': 'S!delwarn @member <index>',
        'summary': 'Deletes a specific warning by number.',
        'details': 'Use S!warns first to inspect the numbered warning list before removing one entry.',
        'permission': 'Staff only',
    },
    'softban': {
        'syntax': 'S!softban @member [reason]',
        'summary': 'Instantly bans and unbans a member to clear recent messages.',
        'details': 'Useful when you want to remove recent content without keeping the member banned permanently.',
        'permission': 'Staff only',
    },
    'lock': {
        'syntax': 'S!lock [reason]',
        'summary': 'Locks the current text channel.',
        'details': 'Prevents @everyone from sending messages until unlocked.',
        'permission': 'Staff only',
    },
    'unlock': {
        'syntax': 'S!unlock [reason]',
        'summary': 'Unlocks the current text channel.',
        'details': 'Restores the default send-message state for @everyone.',
        'permission': 'Staff only',
    },
    'slowmode': {
        'syntax': 'S!slowmode [seconds]',
        'summary': 'Sets slowmode in the current text channel.',
        'details': 'Accepts 0 to 21600 seconds and logs the change.',
        'permission': 'Staff only',
    },
    'nick': {
        'syntax': 'S!nick @member <nickname>',
        'summary': 'Changes a member nickname.',
        'details': 'Requires the same role safety check used by other moderation actions.',
        'permission': 'Staff only',
    },
    'resetnick': {
        'syntax': 'S!resetnick @member',
        'summary': 'Resets a member nickname.',
        'details': 'Removes the server nickname and falls back to the Discord account name.',
        'permission': 'Staff only',
    },
    'loa': {
        'syntax': 'S!loa @member <reason>',
        'summary': 'Logs a leave-of-absence notice.',
        'details': 'Designed for staff scheduling and absence tracking.',
        'permission': 'Staff only',
    },
    'promotion': {
        'syntax': 'S!promotion @member <role_target> <justification>',
        'summary': 'Creates a promotion request entry.',
        'details': 'Use it to document why a staff member should move into a higher role.',
        'permission': 'Staff only',
    },
    'staffreport': {
        'syntax': 'S!staffreport @member <issue>',
        'summary': 'Logs a report about a staff member.',
        'details': 'Best used with clear issue details, timestamps, and context.',
        'permission': 'Staff only',
    },
    'createchannel': {
        'syntax': 'S!createchannel <name> [text|voice|category]',
        'summary': 'Creates a new server channel.',
        'details': 'Supports text, voice, and category creation from inside Discord.',
        'permission': 'Staff only',
    },
    'deletechannel': {
        'syntax': 'S!deletechannel #channel',
        'summary': 'Deletes the selected server channel.',
        'details': 'Only works on channels that belong to the current server.',
        'permission': 'Staff only',
    },
    'renamechannel': {
        'syntax': 'S!renamechannel #channel <new_name>',
        'summary': 'Renames the selected server channel.',
        'details': 'Only works on channels from the current server.',
        'permission': 'Staff only',
    },
    'staffpanel': {
        'syntax': 'S!staffpanel',
        'summary': 'Posts the interactive staff operations panel.',
        'details': 'Creates an embed with buttons for LoA, punishments, warnings, promotions, and staff reports.',
        'permission': 'Staff only',
    },
    'setverification': {
        'syntax': 'S!setverification [#channel]',
        'summary': 'Posts the Roblox verification panel.',
        'details': 'Creates a verify panel with a button that checks Roblox group membership and grants the configured verification roles.',
        'permission': 'Server administrators only',
    },
    'restartbot': {
        'syntax': 'S!restartbot',
        'summary': 'Pulls the latest Git changes and performs a clean bot restart.',
        'details': 'Server administrators only. The bot updates from the tracked upstream branch, shuts down its current client session, releases the single-instance lock, and re-launches itself.',
        'permission': 'Server administrators only',
    },
    'commands': {
        'syntax': 'S!commands',
        'summary': 'Shows the detailed command directory for this bot.',
        'details': 'Lists prefix commands, slash commands, permissions, and what each command is used for.',
        'permission': 'Everyone',
    },
    'cmds': {
        'syntax': 'S!cmds',
        'summary': 'Short alias for the full command directory.',
        'details': 'Opens the same command guide as S!commands.',
        'permission': 'Everyone',
    },
    'announce': {
        'syntax': 'S!announce #channel <announcement text>',
        'summary': 'Posts a styled announcement embed in the selected channel.',
        'details': 'Creates a detailed server-branded announcement with server icon, footer, timestamp, and announcement details.',
        'permission': 'Staff only',
    },
    'settickets': {
        'syntax': 'S!settickets [#panel_channel] [#log_channel]',
        'summary': 'Posts the advanced ticket panel and stores ticket configuration.',
        'details': 'Creates ticket categories if needed and deploys the three-button intake panel for Game Support, Server Support, and Role Request.',
        'permission': 'Staff only',
    },
    'closeticket': {
        'syntax': 'S!closeticket',
        'summary': 'Closes the current ticket channel with transcript logging.',
        'details': 'Works in registered ticket channels and mirrors the close button behavior.',
        'permission': 'Staff only',
    },
    'addticketuser': {
        'syntax': 'S!addticketuser @member',
        'summary': 'Adds a member to the current ticket channel.',
        'details': 'Useful when another player, witness, or staff member needs access to the conversation.',
        'permission': 'Staff only',
    },
    'removeticketuser': {
        'syntax': 'S!removeticketuser @member',
        'summary': 'Removes a member from the current ticket channel.',
        'details': 'Preserves staff access while removing extra participants from a ticket.',
        'permission': 'Staff only',
    },
    'tickettranscript': {
        'syntax': 'S!tickettranscript',
        'summary': 'Generates a transcript file for the current ticket.',
        'details': 'Useful before closing or for handing a case off to higher staff.',
        'permission': 'Staff only',
    },
    'purge': {
        'syntax': 'S!purge [amount]',
        'summary': 'Bulk deletes recent messages.',
        'details': 'Alias for clear with the same moderation logging and embed confirmation.',
        'permission': 'Staff only',
    },
    'iplink': {
        'syntax': 'S!iplink <profile_key> @member',
        'summary': 'Links a member to a shared moderation profile.',
        'details': 'Discord bots cannot see real IP addresses, so this uses a staff-managed profile key to group alts together for mirrored punishments.',
        'permission': 'Staff only',
    },
    'ipwarn': {
        'syntax': 'S!ipwarn <profile_key> @member [reason]',
        'summary': 'Stores a shared warning profile and applies it to linked accounts.',
        'details': 'Future linked members in the same profile inherit those warnings when they join.',
        'permission': 'Staff only',
    },
    'ipmute': {
        'syntax': 'S!ipmute <profile_key> @member [reason]',
        'summary': 'Stores a shared mute profile and applies it to linked accounts.',
        'details': 'Future linked members in the same profile are muted automatically on join.',
        'permission': 'Staff only',
    },
    'iptimeout': {
        'syntax': 'S!iptimeout <profile_key> @member [minutes] [reason]',
        'summary': 'Stores a shared timeout profile and applies it to linked accounts.',
        'details': 'Future linked members in the same profile are timed out automatically on join.',
        'permission': 'Staff only',
    },
    'ipkick': {
        'syntax': 'S!ipkick <profile_key> @member [reason]',
        'summary': 'Stores a shared kick profile and applies it to linked accounts.',
        'details': 'Future linked members in the same profile are kicked automatically when they join.',
        'permission': 'Staff only',
    },
    'ipban': {
        'syntax': 'S!ipban <profile_key> @member [reason]',
        'summary': 'Stores a shared ban profile and applies it to linked accounts.',
        'details': 'Future linked members in the same profile are banned automatically when they join.',
        'permission': 'Staff only',
    },
    'sync': {
        'syntax': '/sync',
        'summary': 'Syncs slash commands with Discord.',
        'details': 'Restricted to the configured bot owner only.',
        'permission': 'Bot owner only',
        'slash': '/sync',
    },
}


COMMAND_LOG_FILE = 'command_logs.txt'


def record_command_log(
    command_type: str,
    user: Union[discord.User, discord.Member],
    guild: Optional[discord.Guild],
    channel: Optional[GuildMessageChannel],
    name: str,
    extra: str = '',
) -> None:
    ts = datetime.utcnow().isoformat()
    guild_text = guild.name if guild else 'DM'
    channel_text = channel.name if channel else 'DM'
    message = f'[{ts}] [{command_type}] {user} ({user.id}) @ {guild_text}/{channel_text} -> {name} {extra}'.strip()
    logging.info(message)
    with open(COMMAND_LOG_FILE, 'a', encoding='utf-8') as f:
        f.write(message + '\n')


@bot.event
async def setup_hook() -> None:
    bot.add_view(StaffPanelView())
    bot.add_view(TicketPanelView())
    bot.add_view(TicketControlView())
    bot.add_view(VerificationPanelView())


async def apply_bot_presence() -> None:
    await bot.change_presence(status=BOT_STATUS, activity=BOT_ACTIVITY)


@bot.event
async def on_ready() -> None:
    global _keepalive_task, _tempban_task
    await apply_bot_presence()
    if keepalive_configured() and _keepalive_task is None:
        _keepalive_task = asyncio.create_task(keepalive_loop())
        logging.info('Keepalive loop started.')
    if _tempban_task is None:
        _tempban_task = asyncio.create_task(tempban_expiry_loop())
        logging.info('Tempban expiry loop started.')
    logging.info(f'Logged in as {bot.user} (ID: {bot.user.id})')
    logging.info('Status set to Do Not Disturb')
    logging.info('------')


@bot.event
async def on_resumed() -> None:
    await apply_bot_presence()
    logging.info('Connection resumed; Do Not Disturb status re-applied.')


@bot.event
async def on_disconnect() -> None:
    logging.warning('Discord connection dropped. Waiting for automatic reconnect or supervised restart.')


@bot.event
async def on_command(ctx: CommandContext) -> None:
    record_command_log(
        'prefix',
        ctx.author,
        ctx.guild,
        ctx.channel if isinstance(ctx.channel, discord.TextChannel) else None,
        ctx.command.name if ctx.command else 'unknown',
        f'args={ctx.args[2:]} kw={ctx.kwargs}',
    )


@bot.event
async def on_command_completion(ctx: CommandContext) -> None:
    logging.info(f'Completed command {ctx.command} by {ctx.author}')


@bot.event
async def on_interaction(interaction: discord.Interaction[commands.Bot]) -> None:
    if interaction.type != discord.InteractionType.application_command:
        return
    command_name = 'unknown'
    if interaction.command is not None and hasattr(interaction.command, 'name'):
        command_name = interaction.command.name
    elif interaction.data:
        command_name = str(interaction.data.get('name', 'unknown'))
    record_command_log(
        'slash',
        interaction.user,
        interaction.guild,
        interaction.channel if isinstance(interaction.channel, discord.TextChannel) else None,
        command_name,
    )


@bot.event
async def on_member_join(member: discord.Member) -> None:
    guild_profiles = get_guild_ip_profiles(member.guild.id)
    for profile_key, profile in guild_profiles.items():
        if str(member.id) in cast(list[str], profile.get('members', [])):
            try:
                await apply_ip_profile_to_member(member.guild, member, profile_key, profile)
            except discord.Forbidden:
                await log_moderation_action(member.guild, 'IP Enforcement Blocked', bot.user or member, member, f'Failed to auto-enforce profile {profile_key} due to missing permissions.')
            except Exception as exc:
                await log_moderation_action(member.guild, 'IP Enforcement Fault', bot.user or member, member, f'Profile {profile_key} failed: {exc}')


@bot.event
async def on_member_ban(guild: discord.Guild, user: Union[discord.Member, discord.User]) -> None:
    await log_moderation_action(guild, 'Ban Registry Sync', bot.user or user, user, 'Discord reported a completed server ban event.')


@bot.event
async def on_member_unban(guild: discord.Guild, user: discord.User) -> None:
    await log_moderation_action(guild, 'Ban Registry Release', bot.user or user, user, 'Discord reported a completed server unban event.')


@bot.event
async def on_member_update(before: discord.Member, after: discord.Member) -> None:
    changes: list[tuple[str, str]] = []
    if before.nick != after.nick:
        changes.append(('Nickname', f'Before: {before.nick or "None"}\nAfter: {after.nick or "None"}'))
    removed_roles = [role for role in before.roles if role not in after.roles and role.name != '@everyone']
    added_roles = [role for role in after.roles if role not in before.roles and role.name != '@everyone']
    if added_roles:
        changes.append(('Roles Added', format_roles(added_roles)))
    if removed_roles:
        changes.append(('Roles Removed', format_roles(removed_roles)))
    if before.pending != after.pending:
        changes.append(('Membership Screening', f'Before: {before.pending}\nAfter: {after.pending}'))
    if not changes:
        return
    embed = discord.Embed(
        title='Member Updated',
        description=f'{after.mention} had profile or role changes.',
        color=EMBED_BLACK,
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(name='Member', value=f'{after} ({after.id})', inline=False)
    for key, value in changes:
        embed.add_field(name=key, value=truncate_field(value), inline=False)
    await send_guild_log(after.guild, embed)


@bot.event
async def on_user_update(before: discord.User, after: discord.User) -> None:
    shared_guilds = [guild for guild in bot.guilds if guild.get_member(after.id) is not None]
    if not shared_guilds:
        return
    changes: list[tuple[str, str]] = []
    if before.name != after.name:
        changes.append(('Username', f'Before: {before.name}\nAfter: {after.name}'))
    if before.display_avatar.url != after.display_avatar.url:
        changes.append(('Avatar', f'[Old Avatar]({before.display_avatar.url})\n[New Avatar]({after.display_avatar.url})'))
    if not changes:
        return
    for guild in shared_guilds:
        embed = discord.Embed(
            title='User Updated',
            description=f'{after} updated a global user setting.',
            color=EMBED_BLACK,
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name='User', value=f'{after} ({after.id})', inline=False)
        for key, value in changes:
            embed.add_field(name=key, value=truncate_field(value), inline=False)
        await send_guild_log(guild, embed)


@bot.command(name='ping')
async def ping(ctx: CommandContext) -> None:
    """Check bot latency."""
    await ctx.send(f'Pong! {bot.latency*1000:.0f}ms')


@bot.tree.command(name='ping', description='Check bot latency')
async def slash_ping(interaction: discord.Interaction[commands.Bot]) -> None:
    await interaction.response.send_message(f'Pong! {bot.latency*1000:.0f}ms')


@bot.tree.command(name='sync', description='Sync application commands')
async def sync_commands(interaction: discord.Interaction[commands.Bot]) -> None:
    if interaction.user.id != BOT_OWNER_ID:
        return await interaction.response.send_message('Only bot owner can sync commands.', ephemeral=True)
    await bot.tree.sync()
    await interaction.response.send_message('Slash commands synced.', ephemeral=True)


@bot.tree.command(name='roleinfo', description='Get role priority info')
async def slash_roleinfo(interaction: discord.Interaction[commands.Bot], member: Optional[discord.Member] = None) -> None:
    resolved_member = member
    if resolved_member is None:
        if not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message('This command can only be used in a server.', ephemeral=True)
        resolved_member = interaction.user
    priority = get_role_priority(resolved_member)
    role_name = ROLE_HIERARCHY[priority-1] if priority > 0 else 'No configured role'
    await interaction.response.send_message(f'{resolved_member.mention} has role priority {priority} ({role_name})')


@bot.tree.command(name='warn', description='Warn a member')
async def slash_warn(interaction: discord.Interaction[commands.Bot], member: discord.Member, reason: str) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return await interaction.response.send_message('This command can only be used in a server.', ephemeral=True)
    if not is_mod_or_admin_member(interaction.user, interaction.guild):
        return await interaction.response.send_message('You do not have permission to warn.', ephemeral=True)
    guild_warns = warn_store.setdefault(str(interaction.guild.id), {})
    member_warns = guild_warns.setdefault(str(member.id), [])
    warning = f'[{datetime.utcnow().isoformat()}] {interaction.user}: {reason}'
    member_warns.append(warning)
    save_warns(warn_store)
    await log_moderation_action(interaction.guild, 'Warn', interaction.user, member, reason, interaction.channel)
    await interaction.response.send_message(f'{member.mention} has been warned. Reason: {reason}')


@bot.tree.command(name='warns', description='View warns for a member')
async def slash_warns(interaction: discord.Interaction[commands.Bot], member: discord.Member) -> None:
    if interaction.guild is None:
        return await interaction.response.send_message('This command can only be used in a server.', ephemeral=True)
    guild_warns = warn_store.get(str(interaction.guild.id), {})
    member_warns = guild_warns.get(str(member.id), [])
    if not member_warns:
        return await interaction.response.send_message(f'{member.mention} has no warnings.')
    await interaction.response.send_message('\n'.join(member_warns[-10:]))


@bot.tree.command(name='clear', description='Clear recent messages')
async def slash_clear(interaction: discord.Interaction[commands.Bot], amount: int = 10) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return await interaction.response.send_message('This command can only be used in a server.', ephemeral=True)
    if not is_mod_or_admin_member(interaction.user, interaction.guild):
        return await interaction.response.send_message('You do not have permission to clear messages.', ephemeral=True)
    if amount < 1 or amount > 100:
        return await interaction.response.send_message('Please specify between 1 and 100.')
    if not supports_purge(interaction.channel):
        return await interaction.response.send_message('This channel does not support bulk deletion.', ephemeral=True)
    purge_channel = cast(GuildMessageChannel, interaction.channel)
    deleted = await purge_channel.purge(limit=amount)
    await log_moderation_action(
        interaction.guild,
        'Clear Messages',
        interaction.user,
        f'{len(deleted)} messages',
        f'Bulk deleted {len(deleted)} messages.',
        interaction.channel,
        extra=[('Requested Amount', str(amount))],
    )
    await interaction.response.send_message(f'Deleted {len(deleted)} messages.', delete_after=5)


@bot.command(name='roleinfo')
@is_mod_or_admin()
async def roleinfo(ctx: CommandContext, member: Optional[discord.Member] = None) -> None:
    _, author = require_guild_context(ctx)
    resolved_member = member or author
    priority = get_role_priority(resolved_member)
    role_name = ROLE_HIERARCHY[priority-1] if priority > 0 else 'No configured role'
    await ctx.send(f'{resolved_member.mention} has role priority {priority} ({role_name})')


@bot.command(name='whois', aliases=['userinfo'])
async def whois(ctx: CommandContext, member: Optional[discord.Member] = None) -> None:
    guild, author = require_guild_context(ctx)
    resolved_member = member or author
    await ctx.send(embed=build_whois_embed(guild, resolved_member))


@bot.command(name='kick')
@is_mod_or_admin()
async def kick(ctx: CommandContext, member: discord.Member, *, reason: str = 'No reason provided') -> None:
    """Kick a member from the guild."""
    guild, author = require_guild_context(ctx)
    if not can_manage_target(author, member):
        await ctx.send('You do not have permission to kick this member.')
        return
    await safe_delete_command_message(ctx)
    details = parse_case_details(reason, default_length='Immediate')
    try:
        await member.kick(reason=details['reason'])
        await log_moderation_action(guild, 'Kick', author, member, details['reason'], ctx.channel)
        await ctx.send(embed=build_action_embed(guild, 'Kick', member, author, details))
    except discord.Forbidden:
        await ctx.send('I do not have permission to kick that user.')
    except Exception as exc:
        await ctx.send(f'Error: {exc}')


@bot.command(name='ban')
@is_mod_or_admin()
async def ban(ctx: CommandContext, member: discord.Member, *, reason: str = 'No reason provided') -> None:
    """Ban a member from the guild."""
    guild, author = require_guild_context(ctx)
    if not can_manage_target(author, member):
        await ctx.send('You do not have permission to ban this member.')
        return
    await safe_delete_command_message(ctx)
    details = parse_case_details(reason, default_length='Permanent')
    try:
        await member.ban(reason=details['reason'], delete_message_days=1)
        await log_moderation_action(guild, 'Ban', author, member, details['reason'], ctx.channel)
        await ctx.send(embed=build_action_embed(guild, 'Ban', member, author, details))
    except discord.Forbidden:
        await ctx.send('I do not have permission to ban that user.')
    except Exception as exc:
        await ctx.send(f'Error: {exc}')


@bot.command(name='permban')
@is_mod_or_admin()
async def permban(ctx: CommandContext, member: discord.Member, *, reason: str = 'No reason provided') -> None:
    """Alias for permanent bans."""
    await ban(ctx, member, reason=reason)


@bot.command(name='tempban')
@is_mod_or_admin()
async def tempban(ctx: CommandContext, member: discord.Member, days: int, *, reason: str = 'No reason provided') -> None:
    """Ban a member for up to 180 days and auto-unban later."""
    guild, author = require_guild_context(ctx)
    if not can_manage_target(author, member):
        await ctx.send('You do not have permission to tempban this member.')
        return
    if days < 1 or days > MAX_TEMPBAN_DAYS:
        await ctx.send(f'Tempban duration must be between 1 and {MAX_TEMPBAN_DAYS} days.')
        return
    await safe_delete_command_message(ctx)
    expires_at = datetime.utcnow() + timedelta(days=days)
    details = parse_case_details(reason, default_length=f'{days} day(s)')
    try:
        await member.ban(reason=f'[Tempban until {expires_at.isoformat()}] {details["reason"]}', delete_message_days=1)
        schedule_tempban(guild.id, member.id, author, details['reason'], expires_at)
        await log_moderation_action(
            guild,
            'Tempban',
            author,
            member,
            details['reason'],
            ctx.channel,
            extra=[
                ('Duration', f'{days} day(s)'),
                ('Expires', discord.utils.format_dt(expires_at.replace(tzinfo=discord.utils.utcnow().tzinfo), style='F')),
            ],
        )
        details['length'] = f'{days} day(s)'
        await ctx.send(embed=build_action_embed(guild, 'Tempban', member, author, details))
    except discord.Forbidden:
        await ctx.send('I do not have permission to tempban that user.')
    except Exception as exc:
        await ctx.send(f'Error: {exc}')


@bot.command(name='unban')
@is_mod_or_admin()
async def unban(ctx: CommandContext, *, member: str) -> None:
    """Unban user by ID or name#discriminator."""
    guild, author = require_guild_context(ctx)
    await safe_delete_command_message(ctx)
    user = await resolve_banned_user(guild, member)
    if user is None:
        await ctx.send('User not found in ban list.')
        return
    try:
        await guild.unban(user)
        clear_tempban(guild.id, user.id)
        await log_moderation_action(guild, 'Unban', author, user, 'Unbanned from guild', ctx.channel)
        details = {
            'reason': 'Unbanned from guild',
            'rule_broken': 'Reversal of previous sanction',
            'evidence': 'Staff review',
            'length': 'Immediate reversal',
        }
        await ctx.send(embed=build_action_embed(guild, 'Unban', user, author, details))
    except Exception as exc:
        await ctx.send(f'Error: {exc}')


@bot.command(name='mute')
@is_mod_or_admin()
async def mute(ctx: CommandContext, member: discord.Member, *, reason: str = 'No reason provided') -> None:
    """Mute a member by adding a mute role."""
    guild, author = require_guild_context(ctx)
    if not can_manage_target(author, member):
        await ctx.send('You do not have permission to mute this member.')
        return
    await safe_delete_command_message(ctx)
    details = parse_case_details(reason, default_length='Until manually removed')
    role_name = 'Muted'
    role = discord.utils.get(guild.roles, name=role_name)
    if role is None:
        role = await guild.create_role(name=role_name, permissions=discord.Permissions.none(), reason='Create mute role')
        for channel in guild.channels:
            await channel.set_permissions(role, send_messages=False, add_reactions=False)

    await member.add_roles(role, reason=details['reason'])
    await log_moderation_action(guild, 'Mute', author, member, details['reason'], ctx.channel)
    await ctx.send(embed=build_action_embed(guild, 'Mute', member, author, details))


@bot.command(name='unmute')
@is_mod_or_admin()
async def unmute(ctx: CommandContext, member: discord.Member) -> None:
    guild, author = require_guild_context(ctx)
    if not can_manage_target(author, member):
        await ctx.send('You do not have permission to unmute this member.')
        return
    await safe_delete_command_message(ctx)
    role = discord.utils.get(guild.roles, name='Muted')
    if role is None:
        await ctx.send('Muted role does not exist.')
        return
    await member.remove_roles(role)
    await log_moderation_action(guild, 'Unmute', author, member, 'Muted role removed', ctx.channel)
    details = {
        'reason': 'Muted role removed',
        'rule_broken': 'Staff reversal',
        'evidence': 'Staff review',
        'length': 'Immediate reversal',
    }
    await ctx.send(embed=build_action_embed(guild, 'Unmute', member, author, details))


@bot.command(name='clear')
@is_mod_or_admin()
async def clear(ctx: CommandContext, amount: int = 10) -> None:
    """Clear recent messages in channel."""
    guild, author = require_guild_context(ctx)
    if amount < 1 or amount > 100:
        await ctx.send('Please specify a number between 1 and 100.')
        return
    await safe_delete_command_message(ctx)
    purge_channel = cast(GuildMessageChannel, ctx.channel)
    deleted = await purge_channel.purge(limit=amount)
    await log_moderation_action(
        guild,
        'Clear Messages',
        author,
        f'{len(deleted)} messages',
        f'Bulk deleted {len(deleted)} messages.',
        ctx.channel if isinstance(ctx.channel, discord.abc.GuildChannel) else None,
        extra=[('Requested Amount', str(amount))],
    )
    details = {
        'reason': f'Bulk deleted {len(deleted)} messages.',
        'rule_broken': 'Channel cleanup',
        'evidence': channel_display_name(ctx.channel),
        'length': f'{len(deleted)} messages removed',
    }
    await ctx.send(embed=build_action_embed(guild, 'Purge', author, author, details), delete_after=10)


@bot.command(name='purge')
@is_mod_or_admin()
async def purge(ctx: CommandContext, amount: int = 10) -> None:
    """Bulk delete recent messages."""
    await clear(ctx, amount)


@bot.command(name='timeout')
@is_mod_or_admin()
async def timeout(ctx: CommandContext, member: discord.Member, minutes: int = 15, *, reason: str = 'No reason provided') -> None:
    """Timeout a member for a number of minutes."""
    guild, author = require_guild_context(ctx)
    if not can_manage_target(author, member):
        await ctx.send('You do not have permission to timeout this member.')
        return
    if minutes < 1 or minutes > 1440:
        await ctx.send('Timeout must be between 1 and 1440 minutes.')
        return
    await safe_delete_command_message(ctx)
    details = parse_case_details(reason, default_length=f'{minutes} minute(s)')
    until = discord.utils.utcnow() + timedelta(minutes=minutes)
    await member.timeout(until, reason=details['reason'])
    await log_moderation_action(
        guild,
        'Timeout',
        author,
        member,
        details['reason'],
        ctx.channel if isinstance(ctx.channel, discord.abc.GuildChannel) else None,
        extra=[('Duration', f'{minutes} minute(s)')],
    )
    await ctx.send(embed=build_action_embed(guild, 'Timeout', member, author, details))


@bot.command(name='untimeout')
@is_mod_or_admin()
async def untimeout(ctx: CommandContext, member: discord.Member, *, reason: str = 'Timeout removed by staff') -> None:
    guild, author = require_guild_context(ctx)
    if not can_manage_target(author, member):
        await ctx.send('You do not have permission to remove this timeout.')
        return
    await safe_delete_command_message(ctx)
    await member.timeout(None, reason=reason)
    details = {
        'reason': reason,
        'rule_broken': 'Staff reversal',
        'evidence': 'Staff review',
        'length': 'Immediate reversal',
    }
    await log_moderation_action(guild, 'Untimeout', author, member, reason, ctx.channel)
    await ctx.send(embed=build_action_embed(guild, 'Untimeout', member, author, details))


@bot.command(name='warn')
@is_mod_or_admin()
async def warn(ctx: CommandContext, member: discord.Member, *, reason: str = 'No reason provided') -> None:
    """Warn a member."""
    guild, author = require_guild_context(ctx)
    await safe_delete_command_message(ctx)
    details = parse_case_details(reason, default_length='Active warning on record')
    guild_warns = warn_store.setdefault(str(guild.id), {})
    member_warns = guild_warns.setdefault(str(member.id), [])
    warning = f'[{datetime.utcnow().isoformat()}] {author}: {details["reason"]}'
    member_warns.append(warning)
    save_warns(warn_store)
    await log_moderation_action(guild, 'Warn', author, member, details['reason'], ctx.channel if isinstance(ctx.channel, discord.abc.GuildChannel) else None)
    await ctx.send(embed=build_action_embed(guild, 'Warn', member, author, details))


@bot.command(name='warns')
@is_mod_or_admin()
async def warns(ctx: CommandContext, member: discord.Member) -> None:
    """View warnings for a member."""
    guild, _ = require_guild_context(ctx)
    guild_warns = warn_store.get(str(guild.id), {})
    member_warns = guild_warns.get(str(member.id), [])
    if not member_warns:
        await ctx.send(f'{member.mention} has no warnings.')
        return
    await ctx.send(f'Warnings for {member.mention} ({len(member_warns)} total):\n{format_warning_history(member_warns)}')


@bot.command(name='banslist')
@is_mod_or_admin()
async def banslist(ctx: CommandContext) -> None:
    guild, author = require_guild_context(ctx)
    ban_lines: list[str] = []
    index = 1
    async for ban_entry in guild.bans():
        user = ban_entry.user
        reason = ban_entry.reason or 'No reason provided'
        ban_lines.append(f'`{index}.` {user} (`{user.id}`)\nReason: {truncate_field(reason, 180)}')
        index += 1
    if not ban_lines:
        await ctx.send('There are no banned users in this server.')
        return
    await log_moderation_action(guild, 'Ban Registry Reviewed', author, f'{len(ban_lines)} banned users', 'Viewed the server ban list.', ctx.channel)
    await send_paginated_embeds(ctx, build_ban_list_embeds(guild, ban_lines))


@bot.command(name='mutedlists')
@is_mod_or_admin()
async def mutedlists(ctx: CommandContext) -> None:
    guild, author = require_guild_context(ctx)
    muted_role = discord.utils.get(guild.roles, name='Muted')
    if muted_role is None:
        await ctx.send('The `Muted` role does not exist in this server.')
        return
    muted_members = [member for member in guild.members if muted_role in member.roles]
    if not muted_members:
        await ctx.send('There are no currently muted members in this server.')
        return
    muted_lines = [
        f'`{index}.` {member} ({member.mention})\nID: `{member.id}`'
        for index, member in enumerate(sorted(muted_members, key=lambda item: item.joined_at or discord.utils.utcnow()), start=1)
    ]
    await log_moderation_action(guild, 'Muted Registry Reviewed', author, f'{len(muted_lines)} muted users', 'Viewed the current muted members list.', ctx.channel)
    await send_paginated_embeds(ctx, build_muted_list_embeds(guild, muted_lines))


@bot.command(name='delwarn')
@is_mod_or_admin()
async def delwarn(ctx: CommandContext, member: discord.Member, index: int) -> None:
    guild, author = require_guild_context(ctx)
    await safe_delete_command_message(ctx)
    guild_warns = warn_store.get(str(guild.id), {})
    member_warns = guild_warns.get(str(member.id), [])
    if not member_warns:
        await ctx.send(f'{member.mention} has no warnings.')
        return
    if index < 1 or index > len(member_warns):
        await ctx.send(f'Warning index must be between 1 and {len(member_warns)}.')
        return
    removed_warning = member_warns.pop(index - 1)
    if member_warns:
        guild_warns[str(member.id)] = member_warns
    else:
        guild_warns.pop(str(member.id), None)
    save_warns(warn_store)
    details = {
        'reason': f'Removed warning #{index}',
        'rule_broken': 'Record adjustment',
        'evidence': truncate_field(removed_warning, 250),
        'length': 'Immediate change',
    }
    await log_moderation_action(guild, 'Delete Warn', author, member, f'Removed warning #{index}: {removed_warning}', ctx.channel)
    await ctx.send(embed=build_action_embed(guild, 'Delete Warn', member, author, details))


@bot.command(name='clearwarns')
@is_mod_or_admin()
async def clearwarns(ctx: CommandContext, member: discord.Member) -> None:
    """Clear warnings for a member."""
    guild, author = require_guild_context(ctx)
    await safe_delete_command_message(ctx)
    guild_warns = warn_store.get(str(guild.id), {})
    if str(member.id) in guild_warns:
        guild_warns.pop(str(member.id), None)
        save_warns(warn_store)
        await log_moderation_action(guild, 'Clear Warns', author, member, 'Warning history cleared', ctx.channel if isinstance(ctx.channel, discord.abc.GuildChannel) else None)
        details = {
            'reason': 'Warning history cleared',
            'rule_broken': 'Record reset',
            'evidence': 'Staff review',
            'length': 'Immediate reversal',
        }
        await ctx.send(embed=build_action_embed(guild, 'Clear Warns', member, author, details))
        return
    await ctx.send(f'{member.mention} has no warnings to clear.')


@bot.command(name='softban')
@is_mod_or_admin()
async def softban(ctx: CommandContext, member: discord.Member, *, reason: str = 'No reason provided') -> None:
    guild, author = require_guild_context(ctx)
    if not can_manage_target(author, member):
        await ctx.send('You do not have permission to softban this member.')
        return
    await safe_delete_command_message(ctx)
    details = parse_case_details(reason, default_length='Instant ban + unban')
    try:
        await member.ban(reason=f'[Softban] {details["reason"]}', delete_message_days=1)
        await guild.unban(discord.Object(id=member.id), reason='Softban completed')
        await log_moderation_action(guild, 'Softban', author, member, details['reason'], ctx.channel)
        await ctx.send(embed=build_action_embed(guild, 'Softban', member, author, details))
    except discord.Forbidden:
        await ctx.send('I do not have permission to softban that user.')
    except Exception as exc:
        await ctx.send(f'Error: {exc}')


@bot.command(name='lock')
@is_mod_or_admin()
async def lock(ctx: CommandContext, *, reason: str = 'Channel locked by staff') -> None:
    guild, author = require_guild_context(ctx)
    if not isinstance(ctx.channel, discord.TextChannel):
        await ctx.send('This command only works in text channels.')
        return
    overwrite = ctx.channel.overwrites_for(guild.default_role)
    overwrite.send_messages = False
    await ctx.channel.set_permissions(guild.default_role, overwrite=overwrite, reason=f'{reason} | {author}')
    await log_moderation_action(guild, 'Lock Channel', author, ctx.channel.name, reason, ctx.channel)
    await ctx.send(f'{ctx.channel.mention} has been locked.')


@bot.command(name='unlock')
@is_mod_or_admin()
async def unlock(ctx: CommandContext, *, reason: str = 'Channel unlocked by staff') -> None:
    guild, author = require_guild_context(ctx)
    if not isinstance(ctx.channel, discord.TextChannel):
        await ctx.send('This command only works in text channels.')
        return
    overwrite = ctx.channel.overwrites_for(guild.default_role)
    overwrite.send_messages = None
    await ctx.channel.set_permissions(guild.default_role, overwrite=overwrite, reason=f'{reason} | {author}')
    await log_moderation_action(guild, 'Unlock Channel', author, ctx.channel.name, reason, ctx.channel)
    await ctx.send(f'{ctx.channel.mention} has been unlocked.')


@bot.command(name='slowmode')
@is_mod_or_admin()
async def slowmode(ctx: CommandContext, seconds: int = 0) -> None:
    guild, author = require_guild_context(ctx)
    if not isinstance(ctx.channel, discord.TextChannel):
        await ctx.send('This command only works in text channels.')
        return
    if seconds < 0 or seconds > 21600:
        await ctx.send('Slowmode must be between 0 and 21600 seconds.')
        return
    await ctx.channel.edit(slowmode_delay=seconds, reason=f'Requested by {author}')
    await log_moderation_action(guild, 'Slowmode', author, ctx.channel.name, f'Set slowmode to {seconds} second(s).', ctx.channel)
    await ctx.send(f'Slowmode set to {seconds} second(s) in {ctx.channel.mention}.')


@bot.command(name='nick')
@is_mod_or_admin()
async def nick(ctx: CommandContext, member: discord.Member, *, nickname: str) -> None:
    guild, author = require_guild_context(ctx)
    if not can_manage_target(author, member):
        await ctx.send('You do not have permission to rename this member.')
        return
    await member.edit(nick=nickname, reason=f'Requested by {author}')
    await log_moderation_action(guild, 'Nickname Change', author, member, f'Nickname changed to {nickname}', ctx.channel)
    await ctx.send(f'{member.mention} nickname changed to `{nickname}`.')


@bot.command(name='resetnick')
@is_mod_or_admin()
async def resetnick(ctx: CommandContext, member: discord.Member) -> None:
    guild, author = require_guild_context(ctx)
    if not can_manage_target(author, member):
        await ctx.send('You do not have permission to reset this nickname.')
        return
    await member.edit(nick=None, reason=f'Requested by {author}')
    await log_moderation_action(guild, 'Nickname Reset', author, member, 'Nickname reset to default', ctx.channel)
    await ctx.send(f'{member.mention} nickname reset.')


@bot.command(name='loa')
@is_mod_or_admin()
async def loa(ctx: CommandContext, member: discord.Member, *, reason: str) -> None:
    """Log a leave-of-absence (LoA) notice."""
    await ctx.send(f'LoA logged for {member.mention}. Reason: {reason}.')


@bot.command(name='promotion')
@is_mod_or_admin()
async def promotion(ctx: CommandContext, member: discord.Member, role_target: str, *, justification: str) -> None:
    """Submit a promotion request."""
    await ctx.send(f'Promotion request for {member.mention} -> {role_target}. Justification: {justification}')


@bot.command(name='staffreport')
@is_mod_or_admin()
async def staffreport(ctx: CommandContext, member: discord.Member, *, issue: str) -> None:
    """Report a staff member issue."""
    await ctx.send(f'Staff report logged for {member.mention}. Issue: {issue}')


@bot.command(name='createchannel')
@is_mod_or_admin()
async def createchannel(ctx: CommandContext, name: str, channel_type: str = 'text') -> None:
    """Create a server channel. Type: text/voice/category."""
    guild, _ = require_guild_context(ctx)
    if channel_type not in ('text', 'voice', 'category'):
        await ctx.send('Channel type must be text, voice, or category.')
        return

    kind = discord.ChannelType.text if channel_type == 'text' else discord.ChannelType.voice if channel_type == 'voice' else discord.ChannelType.category
    channel = await guild.create_text_channel(name) if kind == discord.ChannelType.text else await guild.create_voice_channel(name) if kind == discord.ChannelType.voice else await guild.create_category(name)
    await log_moderation_action(guild, 'Create Channel', require_guild_context(ctx)[1], channel.name, f'Created {channel_type} channel', channel)
    await ctx.send(f'Created {channel_type} channel: {channel_display_name(channel)}')


@bot.command(name='deletechannel')
@is_mod_or_admin()
async def deletechannel(ctx: CommandContext, channel: ChannelTarget) -> None:
    """Delete a channel in this server."""
    guild, author = require_guild_context(ctx)
    if channel.guild != guild:
        await ctx.send('That channel is not in this server.')
        return
    channel_name = channel.name
    await log_moderation_action(guild, 'Delete Channel', author, channel_name, 'Channel deleted', channel)
    await channel.delete(reason=f'Requested by {author}')
    await ctx.send(f'Deleted channel {channel_name}.')


@bot.command(name='renamechannel')
@is_mod_or_admin()
async def renamechannel(ctx: CommandContext, channel: ChannelTarget, *, new_name: str) -> None:
    """Rename a channel."""
    guild, author = require_guild_context(ctx)
    if channel.guild != guild:
        await ctx.send('That channel is not in this server.')
        return
    old_name = channel.name
    await channel.edit(name=new_name, reason=f'Requested by {author}')
    await log_moderation_action(guild, 'Rename Channel', author, old_name, f'Renamed channel to {new_name}', channel)
    await ctx.send(f'Channel renamed to {new_name}.')


@bot.command(name='announce')
@is_mod_or_admin()
async def announce(ctx: CommandContext, channel: discord.TextChannel, *, text: str) -> None:
    guild, author = require_guild_context(ctx)
    await safe_delete_command_message(ctx)
    embed = discord.Embed(
        title='Server Announcement',
        description=truncate_field(text, 4000),
        color=EMBED_BLACK,
        timestamp=discord.utils.utcnow(),
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
        embed.set_author(name=guild.name, icon_url=guild.icon.url, url=guild.icon.url)
        embed.url = guild.icon.url
    else:
        embed.set_author(name=guild.name)
    embed.add_field(name='Announcement Channel', value=channel.mention, inline=False)
    embed.add_field(name='Published By', value=f'{author.mention} ({author.id})', inline=False)
    embed.add_field(name='Server', value=guild.name, inline=False)
    embed.set_footer(text=f'Announcement posted by {author} • {guild.name}')
    await channel.send(embed=embed)
    await log_moderation_action(guild, 'Announcement', author, channel.name, text, channel)


@bot.command(name='settickets')
@is_mod_or_admin()
async def settickets(ctx: CommandContext, panel_channel: Optional[discord.TextChannel] = None, log_channel: Optional[discord.TextChannel] = None) -> None:
    guild, author = require_guild_context(ctx)
    if panel_channel is None and not isinstance(ctx.channel, discord.TextChannel):
        await ctx.send('Please run this in a text channel or specify a panel channel.')
        return
    panel_target = panel_channel or cast(discord.TextChannel, ctx.channel)
    ticket_data = get_guild_ticket_data(guild.id)
    ticket_data['panel_channel_id'] = panel_target.id
    if log_channel is not None:
        ticket_data['log_channel_id'] = log_channel.id
    for ticket_type in TICKET_TYPES:
        await ensure_ticket_category(guild, ticket_type)
    save_ticket_store(ticket_store)

    embed = discord.Embed(
        title='Springlocked! Support Center',
        description='Choose the button that best matches what you need. Each button opens a guided form and creates a private ticket channel for you and staff.',
        color=EMBED_BLACK,
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(
        name='🟢 Game Support',
        value='In-game support, ban appeals that are not Discord server bans, data restore requests, and other gameplay/account issues.',
        inline=False,
    )
    embed.add_field(
        name='🔵 Server Support',
        value='Report users for behavior inside the Discord server, harassment, rule breaking, or moderation concerns.',
        inline=False,
    )
    embed.add_field(
        name='🔴 Role Request',
        value='Apply for the Content Creator role or Artist role with links, samples, and relevant background.',
        inline=False,
    )
    embed.set_footer(text='One open ticket per category per user. Use the buttons below to get started.')
    await panel_target.send(embed=embed, view=TicketPanelView())
    await log_moderation_action(guild, 'Ticket System Setup', author, panel_target.name, 'Posted advanced ticket panel.', panel_target)
    await ctx.send(f'Ticket system deployed in {panel_target.mention}.', delete_after=10)


@bot.command(name='tickettranscript')
@is_mod_or_admin()
async def tickettranscript(ctx: CommandContext) -> None:
    guild, author = require_guild_context(ctx)
    if not isinstance(ctx.channel, discord.TextChannel):
        await ctx.send('This command only works in text channels.')
        return
    ticket_entry = get_ticket_by_channel(ctx.channel.id)
    if ticket_entry is None:
        await ctx.send('This is not a registered ticket channel.')
        return
    transcript = await create_ticket_transcript(ctx.channel)
    transcript_channel = get_ticket_transcript_channel(guild)
    if transcript_channel is None:
        await ctx.send('No transcript channel is available right now.')
        return
    embed = discord.Embed(title='Ticket Transcript Generated', color=EMBED_BLACK, timestamp=discord.utils.utcnow())
    embed.add_field(name='Ticket', value=ctx.channel.mention, inline=False)
    embed.add_field(name='Generated By', value=f'{author} ({author.id})', inline=False)
    await transcript_channel.send(embed=embed, file=transcript)
    await log_moderation_action(guild, 'Ticket Transcript', author, ctx.channel.name, 'Generated ticket transcript.', ctx.channel)
    await ctx.send(f'Transcript sent to {transcript_channel.mention}.')


@bot.command(name='addticketuser')
@is_mod_or_admin()
async def addticketuser(ctx: CommandContext, member: discord.Member) -> None:
    guild, author = require_guild_context(ctx)
    if not isinstance(ctx.channel, discord.TextChannel):
        await ctx.send('This command only works in text channels.')
        return
    if get_ticket_by_channel(ctx.channel.id) is None:
        await ctx.send('This is not a registered ticket channel.')
        return
    await ctx.channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True, reason=f'Ticket access granted by {author}')
    await log_moderation_action(guild, 'Ticket Access Granted', author, member, f'Added to ticket {ctx.channel.name}', ctx.channel)
    await ctx.send(f'{member.mention} has been added to this ticket.')


@bot.command(name='removeticketuser')
@is_mod_or_admin()
async def removeticketuser(ctx: CommandContext, member: discord.Member) -> None:
    guild, author = require_guild_context(ctx)
    if not isinstance(ctx.channel, discord.TextChannel):
        await ctx.send('This command only works in text channels.')
        return
    if get_ticket_by_channel(ctx.channel.id) is None:
        await ctx.send('This is not a registered ticket channel.')
        return
    await ctx.channel.set_permissions(member, overwrite=None, reason=f'Ticket access removed by {author}')
    await log_moderation_action(guild, 'Ticket Access Revoked', author, member, f'Removed from ticket {ctx.channel.name}', ctx.channel)
    await ctx.send(f'{member.mention} has been removed from this ticket.')


@bot.command(name='closeticket')
@is_mod_or_admin()
async def closeticket(ctx: CommandContext) -> None:
    guild, author = require_guild_context(ctx)
    if not isinstance(ctx.channel, discord.TextChannel):
        await ctx.send('This command only works in text channels.')
        return
    ticket_entry = get_ticket_by_channel(ctx.channel.id)
    if ticket_entry is None:
        await ctx.send('This is not a registered ticket channel.')
        return
    guild_id, ticket_data = ticket_entry
    transcript = await create_ticket_transcript(ctx.channel)
    update_ticket(guild_id, ctx.channel.id, status='closed', closed_by_id=author.id, closed_by_name=str(author), closed_at=datetime.utcnow().isoformat())
    log_embed = discord.Embed(title='Ticket Closed', color=EMBED_BLACK, timestamp=discord.utils.utcnow())
    log_embed.add_field(name='Channel', value=f'#{ctx.channel.name}', inline=False)
    log_embed.add_field(name='Closed By', value=f'{author} ({author.id})', inline=False)
    log_embed.add_field(name='Ticket Type', value=TICKET_TYPES[ticket_data["ticket_type"]]['label'], inline=False)
    log_embed.add_field(name='Owner', value=f'{ticket_data.get("owner_name", "Unknown")} ({ticket_data.get("owner_id", 0)})', inline=False)
    await send_ticket_log(guild, log_embed, transcript=transcript)
    remove_ticket(guild_id, ctx.channel.id)
    await ctx.channel.delete(reason=f'Ticket closed by {author}')


@bot.command(name='iplink')
@is_mod_or_admin()
async def iplink(ctx: CommandContext, profile_key: str, member: discord.Member) -> None:
    guild, author = require_guild_context(ctx)
    normalized_key = normalize_ip_profile_key(profile_key)
    profile = get_ip_profile(guild.id, normalized_key, create=True)
    if profile is None:
        await ctx.send('Could not create IP profile.')
        return
    link_member_to_ip_profile(profile, member.id)
    save_ip_store(ip_store)
    await log_moderation_action(guild, 'IP Link', author, member, f'Linked member to IP profile `{normalized_key}`.', ctx.channel)
    await ctx.send(f'Linked {member.mention} to IP profile `{normalized_key}`.')


@bot.command(name='ipwarn')
@is_mod_or_admin()
async def ipwarn(ctx: CommandContext, profile_key: str, member: discord.Member, *, reason: str = 'No reason provided') -> None:
    guild, author = require_guild_context(ctx)
    await safe_delete_command_message(ctx)
    normalized_key = normalize_ip_profile_key(profile_key)
    profile = get_ip_profile(guild.id, normalized_key, create=True)
    if profile is None:
        await ctx.send('Could not create IP profile.')
        return
    link_member_to_ip_profile(profile, member.id)
    warnings = cast(list[dict[str, str]], profile['warnings'])
    details = parse_case_details(reason, default_length='Active warning on linked accounts')
    warnings.append({'reason': details['reason'], 'moderator': str(author), 'timestamp': datetime.utcnow().isoformat()})
    if str(member.id) in cast(list[str], profile['synced_warn_members']):
        cast(list[str], profile['synced_warn_members']).remove(str(member.id))
    impacted = await apply_ip_action_to_linked_members(guild, normalized_key, profile, 'warn', details['reason'], author)
    save_ip_store(ip_store)
    await log_moderation_action(guild, 'IP Warn', author, member, f'Profile `{normalized_key}` warning applied. Reason: {details["reason"]}', ctx.channel, extra=[('Impacted Accounts', ', '.join(impacted) or 'None currently in server')])
    details['length'] = f"{details['length']} • Profile `{normalized_key}`"
    await ctx.send(embed=build_action_embed(guild, 'IP Warn', member, author, details))


@bot.command(name='ipmute')
@is_mod_or_admin()
async def ipmute(ctx: CommandContext, profile_key: str, member: discord.Member, *, reason: str = 'No reason provided') -> None:
    guild, author = require_guild_context(ctx)
    await safe_delete_command_message(ctx)
    normalized_key = normalize_ip_profile_key(profile_key)
    profile = get_ip_profile(guild.id, normalized_key, create=True)
    if profile is None:
        await ctx.send('Could not create IP profile.')
        return
    link_member_to_ip_profile(profile, member.id)
    details = parse_case_details(reason, default_length='Until manually removed')
    profile['sanctions']['mute'] = {
        'active': True,
        'reason': details['reason'],
        'moderator': str(author),
        'timestamp': datetime.utcnow().isoformat(),
    }
    impacted = await apply_ip_action_to_linked_members(guild, normalized_key, profile, 'mute', details['reason'], author)
    save_ip_store(ip_store)
    await log_moderation_action(guild, 'IP Mute', author, member, f'Profile `{normalized_key}` mute applied. Reason: {details["reason"]}', ctx.channel, extra=[('Impacted Accounts', ', '.join(impacted) or 'None currently in server')])
    details['length'] = f"{details['length']} • Profile `{normalized_key}`"
    await ctx.send(embed=build_action_embed(guild, 'IP Mute', member, author, details))


@bot.command(name='iptimeout')
@is_mod_or_admin()
async def iptimeout(ctx: CommandContext, profile_key: str, member: discord.Member, minutes: int = 15, *, reason: str = 'No reason provided') -> None:
    guild, author = require_guild_context(ctx)
    await safe_delete_command_message(ctx)
    normalized_key = normalize_ip_profile_key(profile_key)
    profile = get_ip_profile(guild.id, normalized_key, create=True)
    if profile is None:
        await ctx.send('Could not create IP profile.')
        return
    link_member_to_ip_profile(profile, member.id)
    details = parse_case_details(reason, default_length=f'{minutes} minute(s)')
    profile['sanctions']['timeout'] = {
        'active': True,
        'minutes': minutes,
        'reason': details['reason'],
        'moderator': str(author),
        'timestamp': datetime.utcnow().isoformat(),
    }
    impacted = await apply_ip_action_to_linked_members(guild, normalized_key, profile, 'timeout', details['reason'], author, minutes=minutes)
    save_ip_store(ip_store)
    await log_moderation_action(
        guild,
        'IP Timeout',
        author,
        member,
        f'Profile `{normalized_key}` timeout applied. Reason: {details["reason"]}',
        ctx.channel,
        extra=[('Duration', f'{minutes} minute(s)'), ('Impacted Accounts', ', '.join(impacted) or 'None currently in server')],
    )
    details['length'] = f"{minutes} minute(s) • Profile `{normalized_key}`"
    await ctx.send(embed=build_action_embed(guild, 'IP Timeout', member, author, details))


@bot.command(name='ipkick')
@is_mod_or_admin()
async def ipkick(ctx: CommandContext, profile_key: str, member: discord.Member, *, reason: str = 'No reason provided') -> None:
    guild, author = require_guild_context(ctx)
    await safe_delete_command_message(ctx)
    normalized_key = normalize_ip_profile_key(profile_key)
    profile = get_ip_profile(guild.id, normalized_key, create=True)
    if profile is None:
        await ctx.send('Could not create IP profile.')
        return
    link_member_to_ip_profile(profile, member.id)
    details = parse_case_details(reason, default_length='Immediate')
    profile['sanctions']['kick'] = {
        'active': True,
        'reason': details['reason'],
        'moderator': str(author),
        'timestamp': datetime.utcnow().isoformat(),
    }
    impacted = await apply_ip_action_to_linked_members(guild, normalized_key, profile, 'kick', details['reason'], author)
    save_ip_store(ip_store)
    await log_moderation_action(guild, 'IP Kick', author, member, f'Profile `{normalized_key}` kick applied. Reason: {details["reason"]}', ctx.channel, extra=[('Impacted Accounts', ', '.join(impacted) or 'None currently in server')])
    details['length'] = f"{details['length']} • Profile `{normalized_key}`"
    await ctx.send(embed=build_action_embed(guild, 'IP Kick', member, author, details))


@bot.command(name='ipban')
@is_mod_or_admin()
async def ipban(ctx: CommandContext, profile_key: str, member: discord.Member, *, reason: str = 'No reason provided') -> None:
    guild, author = require_guild_context(ctx)
    await safe_delete_command_message(ctx)
    normalized_key = normalize_ip_profile_key(profile_key)
    profile = get_ip_profile(guild.id, normalized_key, create=True)
    if profile is None:
        await ctx.send('Could not create IP profile.')
        return
    link_member_to_ip_profile(profile, member.id)
    details = parse_case_details(reason, default_length='Permanent')
    profile['sanctions']['ban'] = {
        'active': True,
        'reason': details['reason'],
        'moderator': str(author),
        'timestamp': datetime.utcnow().isoformat(),
    }
    impacted = await apply_ip_action_to_linked_members(guild, normalized_key, profile, 'ban', details['reason'], author)
    save_ip_store(ip_store)
    await log_moderation_action(guild, 'IP Ban', author, member, f'Profile `{normalized_key}` ban applied. Reason: {details["reason"]}', ctx.channel, extra=[('Impacted Accounts', ', '.join(impacted) or 'None currently in server')])
    details['length'] = f"{details['length']} • Profile `{normalized_key}`"
    await ctx.send(embed=build_action_embed(guild, 'IP Ban', member, author, details))


@bot.command(name='commands', aliases=['cmds'])
async def commands_overview(ctx: CommandContext) -> None:
    """Show a detailed command guide for the bot."""
    overview = discord.Embed(
        title='Springlocked! Command Directory',
        description=(
            'This bot supports both prefix commands and slash commands.\n'
            f'Prefix format: `{COMMAND_PREFIX}command`\n'
            'Slash format: `/command`\n'
            'Staff commands require the configured moderation hierarchy or administrator access.'
        ),
        color=EMBED_BLACK,
    )
    overview.add_field(
        name='Available Prefix Commands',
        value=', '.join(
            f'`{COMMAND_PREFIX}{name}`'
            for name in (
                'ping', 'commands', 'roleinfo', 'whois', 'kick', 'ban', 'permban', 'tempban', 'unban',
                'mute', 'unmute', 'clear', 'purge', 'timeout', 'untimeout', 'warn', 'warns', 'banslist', 'mutedlists',
                'delwarn', 'clearwarns', 'softban', 'lock', 'unlock', 'slowmode', 'nick', 'resetnick',
                'settickets', 'closeticket', 'addticketuser', 'removeticketuser', 'tickettranscript',
                'iplink', 'ipwarn', 'ipmute',
                'iptimeout', 'ipkick', 'ipban', 'announce', 'loa', 'promotion', 'setverification', 'restartbot',
                'staffreport', 'createchannel', 'deletechannel', 'renamechannel', 'staffpanel',
            )
        ),
        inline=False,
    )
    overview.add_field(
        name='Available Slash Commands',
        value='`/ping`, `/sync`, `/roleinfo`, `/warn`, `/warns`, `/clear`',
        inline=False,
    )
    overview.set_footer(text=f'Use {COMMAND_PREFIX}commands to review syntax, permissions, and purpose for every command.')

    moderation = discord.Embed(title='Moderation Commands', color=EMBED_BLACK)
    moderation.add_field(
        name='Core Moderation',
        value=truncate_field((
            f"`{COMMAND_GUIDE['kick']['syntax']}`\n{COMMAND_GUIDE['kick']['summary']}\n"
            f"Details: {COMMAND_GUIDE['kick']['details']}\nPermission: {COMMAND_GUIDE['kick']['permission']}\n\n"
            f"`{COMMAND_GUIDE['ban']['syntax']}`\n{COMMAND_GUIDE['ban']['summary']}\n"
            f"Details: {COMMAND_GUIDE['ban']['details']}\nPermission: {COMMAND_GUIDE['ban']['permission']}\n\n"
            f"`{COMMAND_GUIDE['permban']['syntax']}`\n{COMMAND_GUIDE['permban']['summary']}\n"
            f"Details: {COMMAND_GUIDE['permban']['details']}\nPermission: {COMMAND_GUIDE['permban']['permission']}\n\n"
            f"`{COMMAND_GUIDE['tempban']['syntax']}`\n{COMMAND_GUIDE['tempban']['summary']}\n"
            f"Details: {COMMAND_GUIDE['tempban']['details']}\nPermission: {COMMAND_GUIDE['tempban']['permission']}\n\n"
            f"`{COMMAND_GUIDE['unban']['syntax']}`\n{COMMAND_GUIDE['unban']['summary']}\n"
            f"Details: {COMMAND_GUIDE['unban']['details']}\nPermission: {COMMAND_GUIDE['unban']['permission']}\n\n"
            f"`{COMMAND_GUIDE['timeout']['syntax']}`\n{COMMAND_GUIDE['timeout']['summary']}\n"
            f"Details: {COMMAND_GUIDE['timeout']['details']}\nPermission: {COMMAND_GUIDE['timeout']['permission']}\n\n"
            f"`{COMMAND_GUIDE['untimeout']['syntax']}`\n{COMMAND_GUIDE['untimeout']['summary']}\n"
            f"Details: {COMMAND_GUIDE['untimeout']['details']}\nPermission: {COMMAND_GUIDE['untimeout']['permission']}\n\n"
            f"`{COMMAND_GUIDE['clear']['syntax']}`\n{COMMAND_GUIDE['clear']['summary']}\n"
            f"Details: {COMMAND_GUIDE['clear']['details']}\nPermission: {COMMAND_GUIDE['clear']['permission']}\nSlash: `{COMMAND_GUIDE['clear']['slash']}`"
        )),
        inline=False,
    )
    moderation.add_field(
        name='Warnings And Restrictions',
        value=truncate_field((
            f"`{COMMAND_GUIDE['mute']['syntax']}`\n{COMMAND_GUIDE['mute']['summary']}\n"
            f"Details: {COMMAND_GUIDE['mute']['details']}\nPermission: {COMMAND_GUIDE['mute']['permission']}\n\n"
            f"`{COMMAND_GUIDE['unmute']['syntax']}`\n{COMMAND_GUIDE['unmute']['summary']}\n"
            f"Details: {COMMAND_GUIDE['unmute']['details']}\nPermission: {COMMAND_GUIDE['unmute']['permission']}\n\n"
            f"`{COMMAND_GUIDE['warn']['syntax']}`\n{COMMAND_GUIDE['warn']['summary']}\n"
            f"Details: {COMMAND_GUIDE['warn']['details']}\nPermission: {COMMAND_GUIDE['warn']['permission']}\nSlash: `{COMMAND_GUIDE['warn']['slash']}`\n\n"
            f"`{COMMAND_GUIDE['warns']['syntax']}`\n{COMMAND_GUIDE['warns']['summary']}\n"
            f"Details: {COMMAND_GUIDE['warns']['details']}\nPermission: {COMMAND_GUIDE['warns']['permission']}\nSlash: `{COMMAND_GUIDE['warns']['slash']}`\n\n"
            f"`{COMMAND_GUIDE['banslist']['syntax']}`\n{COMMAND_GUIDE['banslist']['summary']}\n"
            f"Details: {COMMAND_GUIDE['banslist']['details']}\nPermission: {COMMAND_GUIDE['banslist']['permission']}\n\n"
            f"`{COMMAND_GUIDE['mutedlists']['syntax']}`\n{COMMAND_GUIDE['mutedlists']['summary']}\n"
            f"Details: {COMMAND_GUIDE['mutedlists']['details']}\nPermission: {COMMAND_GUIDE['mutedlists']['permission']}\n\n"
            f"`{COMMAND_GUIDE['clearwarns']['syntax']}`\n{COMMAND_GUIDE['clearwarns']['summary']}\n"
            f"Details: {COMMAND_GUIDE['clearwarns']['details']}\nPermission: {COMMAND_GUIDE['clearwarns']['permission']}\n\n"
            f"`{COMMAND_GUIDE['delwarn']['syntax']}`\n{COMMAND_GUIDE['delwarn']['summary']}\n"
            f"Details: {COMMAND_GUIDE['delwarn']['details']}\nPermission: {COMMAND_GUIDE['delwarn']['permission']}\n\n"
            f"`{COMMAND_GUIDE['softban']['syntax']}`\n{COMMAND_GUIDE['softban']['summary']}\n"
            f"Details: {COMMAND_GUIDE['softban']['details']}\nPermission: {COMMAND_GUIDE['softban']['permission']}\n\n"
            f"`{COMMAND_GUIDE['lock']['syntax']}`\n{COMMAND_GUIDE['lock']['summary']}\n"
            f"Details: {COMMAND_GUIDE['lock']['details']}\nPermission: {COMMAND_GUIDE['lock']['permission']}\n\n"
            f"`{COMMAND_GUIDE['unlock']['syntax']}`\n{COMMAND_GUIDE['unlock']['summary']}\n"
            f"Details: {COMMAND_GUIDE['unlock']['details']}\nPermission: {COMMAND_GUIDE['unlock']['permission']}\n\n"
            f"`{COMMAND_GUIDE['slowmode']['syntax']}`\n{COMMAND_GUIDE['slowmode']['summary']}\n"
            f"Details: {COMMAND_GUIDE['slowmode']['details']}\nPermission: {COMMAND_GUIDE['slowmode']['permission']}\n\n"
            f"`{COMMAND_GUIDE['nick']['syntax']}`\n{COMMAND_GUIDE['nick']['summary']}\n"
            f"Details: {COMMAND_GUIDE['nick']['details']}\nPermission: {COMMAND_GUIDE['nick']['permission']}\n\n"
            f"`{COMMAND_GUIDE['resetnick']['syntax']}`\n{COMMAND_GUIDE['resetnick']['summary']}\n"
            f"Details: {COMMAND_GUIDE['resetnick']['details']}\nPermission: {COMMAND_GUIDE['resetnick']['permission']}\n\n"
            f"`{COMMAND_GUIDE['ipwarn']['syntax']}`\n{COMMAND_GUIDE['ipwarn']['summary']}\n"
            f"Details: {COMMAND_GUIDE['ipwarn']['details']}\nPermission: {COMMAND_GUIDE['ipwarn']['permission']}\n\n"
            f"`{COMMAND_GUIDE['ipmute']['syntax']}`\n{COMMAND_GUIDE['ipmute']['summary']}\n"
            f"Details: {COMMAND_GUIDE['ipmute']['details']}\nPermission: {COMMAND_GUIDE['ipmute']['permission']}\n\n"
            f"`{COMMAND_GUIDE['iptimeout']['syntax']}`\n{COMMAND_GUIDE['iptimeout']['summary']}\n"
            f"Details: {COMMAND_GUIDE['iptimeout']['details']}\nPermission: {COMMAND_GUIDE['iptimeout']['permission']}\n\n"
            f"`{COMMAND_GUIDE['ipkick']['syntax']}`\n{COMMAND_GUIDE['ipkick']['summary']}\n"
            f"Details: {COMMAND_GUIDE['ipkick']['details']}\nPermission: {COMMAND_GUIDE['ipkick']['permission']}\n\n"
            f"`{COMMAND_GUIDE['ipban']['syntax']}`\n{COMMAND_GUIDE['ipban']['summary']}\n"
            f"Details: {COMMAND_GUIDE['ipban']['details']}\nPermission: {COMMAND_GUIDE['ipban']['permission']}"
        )),
        inline=False,
    )

    management = discord.Embed(title='Management And Utility Commands', color=EMBED_BLACK)
    management.add_field(
        name='Server And Staff Tools',
        value=truncate_field((
            f"`{COMMAND_GUIDE['roleinfo']['syntax']}`\n{COMMAND_GUIDE['roleinfo']['summary']}\n"
            f"Details: {COMMAND_GUIDE['roleinfo']['details']}\nPermission: {COMMAND_GUIDE['roleinfo']['permission']}\nSlash: `{COMMAND_GUIDE['roleinfo']['slash']}`\n\n"
            f"`{COMMAND_GUIDE['loa']['syntax']}`\n{COMMAND_GUIDE['loa']['summary']}\n"
            f"Details: {COMMAND_GUIDE['loa']['details']}\nPermission: {COMMAND_GUIDE['loa']['permission']}\n\n"
            f"`{COMMAND_GUIDE['promotion']['syntax']}`\n{COMMAND_GUIDE['promotion']['summary']}\n"
            f"Details: {COMMAND_GUIDE['promotion']['details']}\nPermission: {COMMAND_GUIDE['promotion']['permission']}\n\n"
            f"`{COMMAND_GUIDE['staffreport']['syntax']}`\n{COMMAND_GUIDE['staffreport']['summary']}\n"
            f"Details: {COMMAND_GUIDE['staffreport']['details']}\nPermission: {COMMAND_GUIDE['staffreport']['permission']}\n\n"
            f"`{COMMAND_GUIDE['setverification']['syntax']}`\n{COMMAND_GUIDE['setverification']['summary']}\n"
            f"Details: {COMMAND_GUIDE['setverification']['details']}\nPermission: {COMMAND_GUIDE['setverification']['permission']}\n\n"
            f"`{COMMAND_GUIDE['restartbot']['syntax']}`\n{COMMAND_GUIDE['restartbot']['summary']}\n"
            f"Details: {COMMAND_GUIDE['restartbot']['details']}\nPermission: {COMMAND_GUIDE['restartbot']['permission']}\n\n"
            f"`{COMMAND_GUIDE['settickets']['syntax']}`\n{COMMAND_GUIDE['settickets']['summary']}\n"
            f"Details: {COMMAND_GUIDE['settickets']['details']}\nPermission: {COMMAND_GUIDE['settickets']['permission']}\n\n"
            f"`{COMMAND_GUIDE['closeticket']['syntax']}`\n{COMMAND_GUIDE['closeticket']['summary']}\n"
            f"Details: {COMMAND_GUIDE['closeticket']['details']}\nPermission: {COMMAND_GUIDE['closeticket']['permission']}\n\n"
            f"`{COMMAND_GUIDE['addticketuser']['syntax']}`\n{COMMAND_GUIDE['addticketuser']['summary']}\n"
            f"Details: {COMMAND_GUIDE['addticketuser']['details']}\nPermission: {COMMAND_GUIDE['addticketuser']['permission']}\n\n"
            f"`{COMMAND_GUIDE['removeticketuser']['syntax']}`\n{COMMAND_GUIDE['removeticketuser']['summary']}\n"
            f"Details: {COMMAND_GUIDE['removeticketuser']['details']}\nPermission: {COMMAND_GUIDE['removeticketuser']['permission']}\n\n"
            f"`{COMMAND_GUIDE['tickettranscript']['syntax']}`\n{COMMAND_GUIDE['tickettranscript']['summary']}\n"
            f"Details: {COMMAND_GUIDE['tickettranscript']['details']}\nPermission: {COMMAND_GUIDE['tickettranscript']['permission']}\n\n"
            f"`{COMMAND_GUIDE['staffpanel']['syntax']}`\n{COMMAND_GUIDE['staffpanel']['summary']}\n"
            f"Details: {COMMAND_GUIDE['staffpanel']['details']}\nPermission: {COMMAND_GUIDE['staffpanel']['permission']}"
        )),
        inline=False,
    )
    management.add_field(
        name='Channel Tools And General Utilities',
        value=truncate_field((
            f"`{COMMAND_GUIDE['createchannel']['syntax']}`\n{COMMAND_GUIDE['createchannel']['summary']}\n"
            f"Details: {COMMAND_GUIDE['createchannel']['details']}\nPermission: {COMMAND_GUIDE['createchannel']['permission']}\n\n"
            f"`{COMMAND_GUIDE['deletechannel']['syntax']}`\n{COMMAND_GUIDE['deletechannel']['summary']}\n"
            f"Details: {COMMAND_GUIDE['deletechannel']['details']}\nPermission: {COMMAND_GUIDE['deletechannel']['permission']}\n\n"
            f"`{COMMAND_GUIDE['renamechannel']['syntax']}`\n{COMMAND_GUIDE['renamechannel']['summary']}\n"
            f"Details: {COMMAND_GUIDE['renamechannel']['details']}\nPermission: {COMMAND_GUIDE['renamechannel']['permission']}\n\n"
            f"`{COMMAND_GUIDE['whois']['syntax']}`\n{COMMAND_GUIDE['whois']['summary']}\n"
            f"Details: {COMMAND_GUIDE['whois']['details']}\nPermission: {COMMAND_GUIDE['whois']['permission']}\n\n"
            f"`{COMMAND_GUIDE['ping']['syntax']}`\n{COMMAND_GUIDE['ping']['summary']}\n"
            f"Details: {COMMAND_GUIDE['ping']['details']}\nPermission: {COMMAND_GUIDE['ping']['permission']}\nSlash: `{COMMAND_GUIDE['ping']['slash']}`\n\n"
            f"`{COMMAND_GUIDE['commands']['syntax']}`\n{COMMAND_GUIDE['commands']['summary']}\n"
            f"Details: {COMMAND_GUIDE['commands']['details']}\nPermission: {COMMAND_GUIDE['commands']['permission']}\n\n"
            f"`{COMMAND_GUIDE['iplink']['syntax']}`\n{COMMAND_GUIDE['iplink']['summary']}\n"
            f"Details: {COMMAND_GUIDE['iplink']['details']}\nPermission: {COMMAND_GUIDE['iplink']['permission']}\n\n"
            f"`{COMMAND_GUIDE['purge']['syntax']}`\n{COMMAND_GUIDE['purge']['summary']}\n"
            f"Details: {COMMAND_GUIDE['purge']['details']}\nPermission: {COMMAND_GUIDE['purge']['permission']}\n\n"
            f"`{COMMAND_GUIDE['announce']['syntax']}`\n{COMMAND_GUIDE['announce']['summary']}\n"
            f"Details: {COMMAND_GUIDE['announce']['details']}\nPermission: {COMMAND_GUIDE['announce']['permission']}\n\n"
            f"`{COMMAND_GUIDE['sync']['syntax']}`\n{COMMAND_GUIDE['sync']['summary']}\n"
            f"Details: {COMMAND_GUIDE['sync']['details']}\nPermission: {COMMAND_GUIDE['sync']['permission']}"
        )),
        inline=False,
    )

    await ctx.send(embeds=[overview, moderation, management])


class StaffPanelView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label='LoA Notice', style=discord.ButtonStyle.primary, custom_id='staffpanel_loa')
    async def loa_notice(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        await interaction.response.send_message(
            f'Use `{COMMAND_PREFIX}loa @user <reason>` to log a Leave of Absence. Keep the report public-safe with schedule and return window.',
            ephemeral=True
        )

    @discord.ui.button(label='Punish User', style=discord.ButtonStyle.danger, custom_id='staffpanel_punish')
    async def punish_user(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        await interaction.response.send_message(
            f'Punish a user with available actions: `{COMMAND_PREFIX}timeout @user <minutes>`, `{COMMAND_PREFIX}warn @user <reason>`, `{COMMAND_PREFIX}tempban @user <days>`, `{COMMAND_PREFIX}ban @user`.\n'
            'Use the higher role comparison to avoid abuse.',
            ephemeral=True
        )

    @discord.ui.button(label='Warns User', style=discord.ButtonStyle.secondary, custom_id='staffpanel_warns')
    async def warns_user(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        await interaction.response.send_message(
            f'Check warns with `{COMMAND_PREFIX}warns @user`. For single delete, use `{COMMAND_PREFIX}delwarn @user <index>`. For clear, use `{COMMAND_PREFIX}clearwarns @user`.',
            ephemeral=True
        )

    @discord.ui.button(label='Promotion Request', style=discord.ButtonStyle.success, custom_id='staffpanel_promotion')
    async def promotion_request(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        await interaction.response.send_message(
            f'Submit promotion requests via `{COMMAND_PREFIX}promotion @user <role_target> <justification>`. Include achievements, tenure, and training status.',
            ephemeral=True
        )

    @discord.ui.button(label='Staff Report', style=discord.ButtonStyle.secondary, custom_id='staffpanel_report')
    async def staff_report(self, interaction: discord.Interaction[commands.Bot], button: discord.ui.Button[Any]) -> None:
        await interaction.response.send_message(
            f'To report staff concerns, use `{COMMAND_PREFIX}staffreport @staff <issue>`. Include log links and timestamps for review committee.',
            ephemeral=True
        )


@bot.command(name='staffpanel')
@is_mod_or_admin()
async def staffpanel(ctx: CommandContext) -> None:
    """Post a staff panel embed with action buttons for moderation workflow."""
    embed = discord.Embed(
        title='Staff Operations Panel',
        description=(
            'Use these tools for staff workflows and compliance.\n'
            '1. LoA Notice: log leaves of absence and fallback coverage.\n'
            '2. Punish User: quick path to timeout/warn/kick/ban with role checks.\n'
            '3. Warns User: view warnings and follow up with coaching.\n'
            '4. Promotion Request: track and submit role elevation requests.\n'
            '5. Staff Report: confidential staff conduct report to upper management.'
        ),
        color=EMBED_BLACK
    )
    embed.add_field(name='How to use', value='Click buttons for command templates and actionable guidance.', inline=False)
    embed.add_field(name='Current hierarchy', value='Junior Mod < Moderator < Senior Mod < Head Mod < Administrator', inline=False)
    embed.set_footer(text='Only staff with appropriate role permissions can use this panel.')

    view = StaffPanelView()
    await ctx.send(embed=embed, view=view)


@bot.command(name='setverification')
@is_server_admin()
async def setverification(ctx: CommandContext, channel: Optional[discord.TextChannel] = None) -> None:
    """Post the Roblox verification panel."""
    guild, author = require_guild_context(ctx)
    target_channel = channel or (ctx.channel if isinstance(ctx.channel, discord.TextChannel) else None)
    if target_channel is None:
        await ctx.send('Please run this in a text channel or specify a target channel.')
        return
    await target_channel.send(embed=build_verification_panel_embed(guild), view=VerificationPanelView())
    await log_moderation_action(
        guild,
        'Verification Panel Deployed',
        author,
        target_channel.name,
        'Posted the Roblox verification panel.',
        target_channel,
    )
    await ctx.send(f'Verification panel deployed in {target_channel.mention}.', delete_after=10)


@bot.command(name='restartbot')
@is_server_admin()
async def restartbot(ctx: CommandContext) -> None:
    """Update the codebase from Git and restart the bot as a single clean instance."""
    global _restart_requested, _restart_requested_by, _restart_status
    guild, author = require_guild_context(ctx)
    await ctx.send('Checking for updates and preparing a clean restart. The bot will come back automatically if the update succeeds.')

    try:
        update_result = await update_codebase()
    except RuntimeError as exc:
        await ctx.send(f'Restart cancelled: {exc}')
        return

    _restart_requested = True
    _restart_requested_by = f'{author} ({author.id})'
    _restart_status = update_result
    await log_moderation_action(
        guild,
        'Bot Lifecycle Restart',
        author,
        'Springlocked! bot process',
        f'Restart requested after update. Result: {update_result}',
        ctx.channel if isinstance(ctx.channel, discord.abc.GuildChannel) else None,
    )
    await ctx.send('Update complete. Restarting the bot now.')
    await bot.close()


if __name__ == '__main__':
    token = os.getenv('DISCORD_TOKEN')
    if not token:
        raise SystemExit('Please set DISCORD_TOKEN environment variable.')
    acquire_instance_lock()

    async def run_bot_forever() -> None:
        global _restart_requested
        delay = RECONNECT_BASE_DELAY
        while True:
            try:
                async with bot:
                    await bot.start(token, reconnect=True)
            except discord.LoginFailure as exc:
                raise SystemExit('Discord rejected the bot token. Update DISCORD_TOKEN and try again.') from exc
            except KeyboardInterrupt:
                logging.info('Shutdown requested from terminal. Closing bot.')
                break
            except Exception as exc:
                logging.exception('Bot stopped unexpectedly: %s', exc)
                if _restart_requested:
                    logging.info('Restart requested by %s. Leaving supervisor loop.', _restart_requested_by)
                    break
                logging.info('Restarting bot in %s seconds.', delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, RECONNECT_MAX_DELAY)
            else:
                if _restart_requested:
                    logging.info('Bot restart requested by %s. Latest update result: %s', _restart_requested_by, _restart_status)
                    break
                logging.warning('Bot client exited cleanly. Restarting in %s seconds.', delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, RECONNECT_MAX_DELAY)

    try:
        asyncio.run(run_bot_forever())
    except KeyboardInterrupt:
        logging.info('Bot process stopped.')
    finally:
        if _restart_requested:
            restart_current_process()
        release_instance_lock()
