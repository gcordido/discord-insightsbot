import discord 
from discord.ext import commands, tasks
import json
from datetime import datetime, timedelta, timezone
import httpx
from connections import create_client, get_response
from zoneinfo import ZoneInfo
import asyncio
import signal
from os import environ as env
from dotenv import load_dotenv
from discord import app_commands
import os
from io import BytesIO
from pathlib import Path
from discord import File
from sentiment import score_messages, summarize_scores, FILTERED_ROLES
from azure.storage.blob import BlobServiceClient, ContainerClient
from azure.core.exceptions import ResourceExistsError
import logging
from openai import BadRequestError
from aiohttp import web

logging.basicConfig(
    level=logging.INFO,
    format='{"time":"%(asctime)s","level":"%(levelname)s","module":"%(module)s","message":"%(message)s"}',
    datefmt='%Y-%m-%dT%H:%M:%S'
)
logger = logging.getLogger(__name__)

load_dotenv()
discord_guild_id = env.get("DISCORD_GUILD")
discord_token = env.get("DISCORD_TOKEN")
azure_conn_str = env.get("AZURE_STORAGE_CONNECTION_STRING")
azure_container = env.get("AZURE_STORAGE_CONTAINER_NAME")
HEALTH_PORT = int(env.get("HEALTH_PORT", "5000"))
INSIGHTS_CHANNEL_NAME = "insights"

# Module-level blob container client (initialized in Client.on_ready)
_container_client: ContainerClient | None = None

REPORT_CHANNELS = [
    "foundry-general-discussion",
    "ai-agents",
    "foundry-local",
    "sk-dotnet",
    "sk-python",
    "foundry-models"
]

UX_REPORT_CHANNELS = [
    "foundry-general-discussion",
    "azure-openai",
    "foundry-models",
    "ai-agents",
    "mcp",
    "foundry-local",
    "ai-agents-for-beginners",
    "foundry-iq",
    "startups-and-founders",
    "foundry-tools",
    "security",
    "observability",
    "mcp-for-beginners",
    "ai-toolkit",
    "vs-code",
    "ai-templates"
]

# ── Shared Helpers ──────────────────────────────────────────────────────────────

def parse_date_range(date_range: str | None, default_days: int = 60) -> tuple[datetime, datetime]:
    """Parse 'MM-DD-YYYY to MM-DD-YYYY' string, or return a default window ending now."""
    now = datetime.now(timezone.utc)
    if date_range:
        parts = date_range.split(" to ")
        if len(parts) != 2:
            raise ValueError(
                "Invalid date range format. Expected 'MM-DD-YYYY to MM-DD-YYYY'."
            )
        start_str, end_str = (p.strip() for p in parts)
        try:
            start = datetime.strptime(start_str, "%m-%d-%Y").replace(tzinfo=timezone.utc)
            end = (
                datetime.strptime(end_str, "%m-%d-%Y")
                .replace(tzinfo=timezone.utc)
                .replace(hour=23, minute=59, second=59)
            )
        except ValueError as exc:
            raise ValueError(
                "Invalid date(s) in date range. Expected 'MM-DD-YYYY to MM-DD-YYYY'."
            ) from exc
        return start, end
    return now - timedelta(days=default_days), now


async def fetch_channel_messages(channel: discord.TextChannel, start: datetime, end: datetime,
                                  include_links: bool = False, truncate: int | None = None) -> list[dict]:
    """Fetch messages from a channel within a date range."""
    messages = []
    async for msg in channel.history(limit=1000, after=start, before=end, oldest_first=True):
        content = msg.content.strip() if truncate else msg.content
        if truncate and not content:
            continue
        entry = {'author': msg.author.name, 'content': content[:truncate] if truncate else msg.content}
        if include_links:
            entry['link'] = msg.jump_url
            entry['author_role'] = str(getattr(msg.author, 'top_role', 'None'))
        messages.append(entry)
    return messages


async def check_permissions(interaction: discord.Interaction) -> bool:
    """Check channel restriction and user permissions. Returns True if allowed."""
    if interaction.channel.name.lower() != INSIGHTS_CHANNEL_NAME:
        if interaction.response.is_done():
            await interaction.followup.send(f"This command can only be used in #{INSIGHTS_CHANNEL_NAME}.", ephemeral=True)
        else:
            await interaction.response.send_message(f"This command can only be used in #{INSIGHTS_CHANNEL_NAME}.", ephemeral=True)
        return False
    if not interaction.user.guild_permissions.manage_messages:
        if interaction.response.is_done():
            await interaction.followup.send("You do not have permission to use this command.", ephemeral=True)
        else:
            await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return False
    return True


FILTER_BATCH_SIZE = 25
FILTER_MAX_COMPLETION_TOKENS = 8192
UX_FILTER_PROMPT = (Path(__file__).parent / "sys_messages" / "ux_filter.txt").read_text()


async def filter_design_messages(ai_client, messages: list[dict]) -> list[dict]:
    """Filter messages to only design/UX-related feedback from community members."""
    community_msgs = [msg for msg in messages if msg.get('author_role', '') not in FILTERED_ROLES]

    if not community_msgs:
        return []

    design_messages = []
    total_batches = (len(community_msgs) + FILTER_BATCH_SIZE - 1) // FILTER_BATCH_SIZE

    for i in range(0, len(community_msgs), FILTER_BATCH_SIZE):
        batch = community_msgs[i:i + FILTER_BATCH_SIZE]
        batch_num = i // FILTER_BATCH_SIZE + 1
        try:
            response = await get_response(
                ai_client,
                prompt=json.dumps(batch),
                system_message=UX_FILTER_PROMPT,
                max_completion_tokens=FILTER_MAX_COMPLETION_TOKENS,
            )
            cleaned = response.strip()
            if cleaned.startswith("```"):
                cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
            filtered = json.loads(cleaned)
            design_messages.extend(filtered)
            logger.info(f"UX filter batch {batch_num}/{total_batches}: {len(filtered)} design messages found")
        except Exception as e:
            logger.warning(f"UX filter batch {batch_num}/{total_batches} failed, skipping: {e}")

    return design_messages


def _sanitize_blob_filename(filename: str) -> str:
    """
    Sanitize a filename for use as an Azure Blob name and Discord attachment.

    - Removes directory components and path traversal segments.
    - Restricts characters to alphanumerics plus '.', '_', and '-'.
    - Strips leading/trailing dots.
    - Ensures a non-empty name and truncates to a safe length.
    """
    # Drop any directory portion and trim whitespace
    name = os.path.basename(filename).strip()

    # Normalize separators and remove '.' / '..' segments
    parts = [
        part for part in name.replace("\\", "/").split("/")
        if part not in ("", ".", "..")
    ]
    safe = "-".join(parts) or "output"

    # Allow only alphanumeric characters and a small safe set
    safe = "".join(
        c if (c.isalnum() or c in (".", "_", "-")) else "_"
        for c in safe
    )

    # Remove leading/trailing dots and ensure non-empty
    safe = safe.strip(".") or "output"

    # Azure Blob names can be long; keep within a reasonable limit
    return safe[:1024]


def write_output(filename: str, content: str, as_json: bool = False) -> discord.File:
    """Serialize content, upload to Azure Blob Storage, and return a discord.File for sending."""
    data = json.dumps(content, ensure_ascii=False, indent=4) if as_json else content
    blob_bytes = data.encode('utf-8')

    safe_filename = _sanitize_blob_filename(filename)
    if safe_filename != filename:
        logger.warning(f"Sanitized filename from '{filename}' to '{safe_filename}' for blob storage and Discord")

    if _container_client is not None:
        try:
            _container_client.upload_blob(safe_filename, blob_bytes, overwrite=True)
            logger.info(f"Uploaded {safe_filename} to blob storage ({len(blob_bytes)} bytes)")
        except Exception as e:
            logger.error(f"Failed to upload {safe_filename} to blob storage: {e}")
    else:
        logger.warning(f"Blob storage not available; {safe_filename} only sent to Discord")

    return discord.File(BytesIO(blob_bytes), filename=safe_filename)

class Client(commands.Bot):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.health_app: web.Application | None = None
        self.health_runner: web.AppRunner | None = None
        self._is_ready = False
        
    async def on_ready(self):
        logger.info(f'Logged on as {self.user}')
        try:
            synced = await self.tree.sync(guild=GUILD_ID)
            logger.info(f'Synced {len(synced)} commands to {GUILD_ID.id}')
        except Exception as e:
            logger.error(f'Command sync failed: {e}')

        try:
            self.azure_client = create_client()
            logger.info('OpenAI client created successfully')
        except Exception as e:
            logger.error(f'OpenAI client init failed: {e}')

        if azure_conn_str and azure_container:
            asyncio.create_task(self._init_azure_blob())
        else:
            logger.info('Skipping Azure blob storage: missing connection string or container name')

        self._is_ready = True
        asyncio.create_task(self._start_health_server())
    
    async def _start_health_server(self):
        """Start a lightweight HTTP health check server on port 5000."""
        try:
            self.health_app = web.Application()
            self.health_app.router.add_get('/health', self._health_handler)
            self.health_runner = web.AppRunner(self.health_app)
            await self.health_runner.setup()
            site = web.TCPSite(self.health_runner, '0.0.0.0', HEALTH_PORT)
            await site.start()
            logger.info(f'Health check server started on port {HEALTH_PORT}')
        except Exception as e:
            logger.error(f'Failed to start health check server: {e}')

    async def _health_handler(self, request: web.Request) -> web.Response:
        """Returns 200 if the bot is connected and ready, 503 otherwise."""
        if self._is_ready and not self.is_closed():
            return web.json_response({'status': 'healthy', 'latency_ms': round(self.latency * 1000, 1)})
        return web.json_response({'status': 'unhealthy'}, status=503)

    async def close(self):
        """Graceful shutdown: stop health server, then close bot."""
        logger.info('Shutting down gracefully...')
        if self.health_runner:
            await self.health_runner.cleanup()
            logger.info('Health check server stopped')
        await super().close()
        logger.info('Bot disconnected')

    async def _init_azure_blob(self):
        """Initialize Azure Blob Storage in background to avoid blocking the event loop"""
        try:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, self._setup_azure_blob)
            logger.info('Azure blob storage initialized')
        except ValueError:
            logger.warning('Skipping Azure blob storage due to invalid connection string')
        except Exception as e:
            logger.error(f'Azure blob storage initialization failed: {e}')
    
    def _setup_azure_blob(self):
        """Synchronous Azure Blob setup to be run in executor"""
        global _container_client
        blob_service = BlobServiceClient.from_connection_string(azure_conn_str)
        container_client = blob_service.get_container_client(azure_container)
        try:
            container_client.create_container()
        except ResourceExistsError:
            # Container already exists; proceed using the existing container.
            logger.info(f'Container already exists, using existing container: {azure_container}')
        _container_client = container_client
        logger.info(f'Connected to container: {azure_container}')

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
client = Client(command_prefix="!", intents=intents)

GUILD_ID = discord.Object(id=int(discord_guild_id)) if discord_guild_id else None

# ── Commands ────────────────────────────────────────────────────────────────────

@client.tree.command(name='getmessages', description='Get messages from a channel in a JSON format', guild=GUILD_ID)
@app_commands.describe(target="Channel to retrieve messages from", date_range="Optional date range 'MM-DD-YYYY to MM-DD-YYYY' (e.g., '06-01-2025 to 06-30-2025')")
async def getMessages(interaction: discord.Interaction, target: discord.TextChannel, date_range: str = None):
    if not await check_permissions(interaction):
        return

    await interaction.response.defer(ephemeral=True, thinking=True)

    try:
        start_date, end_date = parse_date_range(date_range)
    except ValueError:
        await interaction.followup.send("Invalid date range format. Use 'MM-DD-YYYY to MM-DD-YYYY'", ephemeral=True)
        return

    messages = await fetch_channel_messages(target, start_date, end_date, include_links=True)
    
    file_name = f'messages-{target.name}{end_date.strftime("%Y-%m-%d")}.json'
    output_file = write_output(file_name, messages, as_json=True)
    
    await interaction.followup.send(content='Here is your JSON file:', file=output_file, ephemeral=True)

@client.tree.command(name='summarize', description='Summarize messages in a channel over a date range', guild=GUILD_ID)
@app_commands.describe(target="Channel to summarize", date_range="Optional date range in format 'MM-DD-YYYY to MM-DD-YYYY' (e.g., '06-01-2025 to 06-30-2025')")
async def summarize(interaction: discord.Interaction, target: discord.TextChannel, date_range: str = None):
    if not await check_permissions(interaction):
        return

    await interaction.response.defer(ephemeral=True, thinking=True)

    try:
        start_date, end_date = parse_date_range(date_range)
    except ValueError:
        await interaction.followup.send("Invalid date range format. Use 'MM-DD-YYYY to MM-DD-YYYY'", ephemeral=True)
        return

    channel_name = target.name
    messages = await fetch_channel_messages(target, start_date, end_date, truncate=500)

    logger.info(f"Found {len(messages)} messages in {channel_name} from {start_date} to {end_date}")
    
    if not messages:
        await interaction.followup.send(f"No messages found in #{channel_name} for the specified date range.", ephemeral=True)
        return

    MAX_MESSAGES = 300
    if len(messages) > MAX_MESSAGES:
        logger.info(f"Truncating from {len(messages)} to {MAX_MESSAGES} messages to fit context window")
        messages = messages[:MAX_MESSAGES]

    sys_path = Path(__file__).parent / "sys_messages" / "summarize.txt"
    date_range_str = f"{start_date.strftime('%m-%d-%Y')} to {end_date.strftime('%m-%d-%Y')}"
    sys_message = sys_path.read_text().format(channel_name=channel_name, date_range=date_range_str)

    prompt_text = json.dumps(messages)
    logger.info(f"Approximate prompt tokens: {len(prompt_text) // 4}")

    try:
        logger.info("Sending summarize request to OpenAI API...")
        response = await get_response(client.azure_client, prompt=prompt_text, system_message=sys_message)
        
        if not response:
            await interaction.followup.send("OpenAI returned an empty response. Please try again.", ephemeral=True)
            return
        
        file_name = f'summary-{channel_name}{end_date.strftime("%Y-%m-%d")}.md'
        output_file = write_output(file_name, response)
        
        await interaction.followup.send(content='Here is your markdown file:', file=output_file, ephemeral=True)
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error during summarize: {e}")
        await interaction.followup.send(f"An error occurred: {e}", ephemeral=True)
        
@client.tree.command(name='analyze', description='Creates a Sentiment Analysis report for messages over a date range in a channel', guild=GUILD_ID)
@app_commands.describe(target="Channel to analyze", date_range="Optional date range in format 'MM-DD-YYYY to MM-DD-YYYY'")
async def analyze(interaction: discord.Interaction, target: discord.TextChannel, date_range: str = None):
    if not await check_permissions(interaction):
        return

    await interaction.response.defer(ephemeral=True, thinking=True)

    try:
        start_date, end_date = parse_date_range(date_range)
    except ValueError:
        await interaction.followup.send("Invalid date range format. Use 'MM-DD-YYYY to MM-DD-YYYY'", ephemeral=True)
        return

    date_range_str = f"{start_date.strftime('%B %d, %Y')} - {end_date.strftime('%B %d, %Y')}"
    channel_name = target.name
    messages = await fetch_channel_messages(target, start_date, end_date, include_links=True)

    sys_path = Path(__file__).parent / "sys_messages" / "analyze.txt"
    sys_message = sys_path.read_text().format(channel_name=channel_name, date_range_str=date_range_str)

    try:
        logger.info("Scoring messages for analysis...")
        scored_messages = await score_messages(client.azure_client, messages)
        stats = summarize_scores(scored_messages)
        
        logger.info("Generating analysis report...")
        response = await get_response(
            client.azure_client,
            prompt=json.dumps(scored_messages),
            system_message=sys_message
        )
        breakdown = (
            "## Sentiment Breakdown\n"
            f"Positive: {stats['positive_pct']:.1f}%, Negative: {stats['negative_pct']:.1f}%, Neutral: {stats['neutral_pct']:.1f}%\n\n"
        )
        content = breakdown + response
        file_name = f'analysis-{channel_name}{end_date.strftime("%Y-%m-%d")}.md'
        output_file = write_output(file_name, content)
        await interaction.followup.send(content='Here is your markdown file:', file=output_file, ephemeral=True)
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error during analyze: {e}")
        await interaction.followup.send(f"An error occurred: {e}", ephemeral=True)


@client.tree.command(name='sentiment', description='Generates a sentiment analysis report over a date range in a channel', guild=GUILD_ID)
@app_commands.describe(target="Channel to analyze", date_range="Optional date range in format 'MM-DD-YYYY to MM-DD-YYYY'")
async def get_sentiment(interaction: discord.Interaction, target: discord.TextChannel, date_range: str = None):
    if not await check_permissions(interaction):
        return

    await interaction.response.defer(ephemeral=True, thinking=True)

    try:
        start_date, end_date = parse_date_range(date_range)
    except ValueError:
        await interaction.followup.send("Invalid date range format. Use 'MM-DD-YYYY to MM-DD-YYYY'", ephemeral=True)
        return

    messages = await fetch_channel_messages(target, start_date, end_date, include_links=True)

    try:
        logger.info("Scoring messages for sentiment...")
        scored_messages = await score_messages(client.azure_client, messages)

        file_name = f'sentiment-{target.name}{end_date.strftime("%Y-%m-%d")}.json'
        output_file = write_output(file_name, scored_messages, as_json=True)
        await interaction.followup.send(content='Here is your sentiment-scored JSON file:', file=output_file, ephemeral=True)
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error during sentiment: {e}")
        await interaction.followup.send(f"An error occurred: {e}", ephemeral=True)


@client.tree.command(name='new_report', description='Generates a sentiment analysis report for a group of channels', guild=GUILD_ID)
@app_commands.describe(date_range="Optional date range in format 'MM-DD-YYYY to MM-DD-YYYY' (e.g., '06-01-2025 to 06-30-2025')")
async def report_fix(interaction: discord.Interaction, date_range: str = None):
    if not await check_permissions(interaction):
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    if date_range:
        try:
            start_utc, end_utc = parse_date_range(date_range)
        except ValueError:
            await interaction.followup.send("Invalid date range format. Use 'MM-DD-YYYY to MM-DD-YYYY' (e.g., '06-01-2025 to 06-30-2025')", ephemeral=True)
            return
    else:
        start_utc, end_utc = get_static_range(14)

    try:
        content, file_name = await build_pulse_report(
            client, start_utc, end_utc,
            channels=REPORT_CHANNELS,
            guild=interaction.guild
        )
        output_file = write_output(file_name, content)
        await interaction.followup.send(content='Here is your report:', file=output_file, ephemeral=True)
    except BadRequestError as e:
        if "content_filter" in str(e) or "ResponsibleAIPolicyViolation" in str(e):
            await interaction.followup.send(
                "⚠️ **Content Filter Error**: The report generation was blocked by Azure OpenAI's content management policy. "
                "This can happen when the message content triggers safety filters. "
                "Please try running the report again with a different date range or contact an administrator if the issue persists.",
                ephemeral=True
            )
        else:
            raise
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error during report: {e}")
        await interaction.followup.send(f"An error occurred: {e}", ephemeral=True)


@client.tree.command(name='ux_report', description='Generates a UX/design feedback report from community channels', guild=GUILD_ID)
@app_commands.describe(date_range="Optional date range in format 'MM-DD-YYYY to MM-DD-YYYY' (e.g., '06-01-2025 to 06-30-2025')")
async def ux_report(interaction: discord.Interaction, date_range: str = None):
    await interaction.response.defer(ephemeral=True, thinking=True)

    if not await check_permissions(interaction):
        return

    if date_range:
        try:
            start_utc, end_utc = parse_date_range(date_range)
        except ValueError:
            await interaction.followup.send("Invalid date range format. Use 'MM-DD-YYYY to MM-DD-YYYY' (e.g., '06-01-2025 to 06-30-2025')", ephemeral=True)
            return
    else:
        start_utc, end_utc = get_static_range(14)

    try:
        content, file_name = await build_ux_report(
            client, start_utc, end_utc,
            channels=UX_REPORT_CHANNELS,
            guild=interaction.guild
        )
        output_file = write_output(file_name, content)
        await interaction.followup.send(content='Here is your UX feedback report:', file=output_file, ephemeral=True)
    except BadRequestError as e:
        if "content_filter" in str(e) or "ResponsibleAIPolicyViolation" in str(e):
            await interaction.followup.send(
                "⚠️ **Content Filter Error**: The report generation was blocked by Azure OpenAI's content management policy. "
                "This can happen when the message content triggers safety filters. "
                "Please try running the report again with a different date range or contact an administrator if the issue persists.",
                ephemeral=True
            )
        else:
            raise
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error during UX report: {e}")
        await interaction.followup.send(f"An error occurred: {e}", ephemeral=True)

# ── Report Builder ──────────────────────────────────────────────────────────────

async def build_pulse_report(bot: Client, start: datetime, end: datetime,
                              channels: list[str], guild=None) -> tuple[str, str]:
    """Core report logic shared by slash command and scheduler. Returns (content, filename)."""
    all_messages = []
    for ch_name in channels:
        if guild:
            channel_obj = discord.utils.get(guild.text_channels, name=ch_name)
        else:
            channel_obj = discord.utils.get(bot.get_all_channels(), name=ch_name)
        if not channel_obj:
            logger.warning(f"Channel '{ch_name}' not found, skipping")
            continue
        async for msg in channel_obj.history(limit=1000, after=start, before=end, oldest_first=True):
            all_messages.append({
                'channel': ch_name,
                'author': msg.author.name,
                'content': msg.content,
                'link': msg.jump_url,
                'author_role': str(getattr(msg.author, 'top_role', 'None'))
            })
        logger.info(f"Collected messages from #{ch_name}")

    logger.info("Scoring messages for report...")
    scored_messages = await score_messages(bot.azure_client, all_messages)
    stats = summarize_scores(scored_messages)

    prompt_file = Path(__file__).parent / "sys_messages" / "new_report.txt"
    prompts = json.loads(prompt_file.read_text())

    community_messages = [m for m in all_messages if m.get('author_role', '') not in FILTERED_ROLES]

    logger.info("Generating Key Takeaways...")
    key_takeaways = await get_response(
        bot.azure_client, prompt=json.dumps(community_messages),
        system_message=prompts["key_takeaways"]
    )
    logger.info("Generating Sentiment Summary...")
    sentiment_sys = prompts["sentiment_summary"].format(**stats)
    sentiment_summary = await get_response(
        bot.azure_client, prompt=json.dumps(scored_messages),
        system_message=sentiment_sys
    )
    logger.info("Generating Opportunities...")
    opportunities = await get_response(
        bot.azure_client, prompt=json.dumps(scored_messages),
        system_message=prompts["opportunities"]
    )

    date_range_str = f"{start.strftime('%Y-%m-%d')} - {end.strftime('%Y-%m-%d')}"
    content = (
        "# Azure AI Foundry Discord Pulse Report\n\n"
        f"**Date Range:** {date_range_str}\n\n"
        + key_takeaways + "\n\n"
        + "## Sentiment Breakdown\n"
        + f"Positive: {stats['positive_pct']:.1f}%, Negative: {stats['negative_pct']:.1f}%, Neutral: {stats['neutral_pct']:.1f}%\n\n"
        + sentiment_summary + "\n\n" + opportunities
    )
    file_name = f"new_report-{datetime.now(timezone.utc).strftime('%Y-%m-%d_%Hh')}.md"
    return content, file_name


async def build_ux_report(bot: Client, start: datetime, end: datetime,
                          channels: list[str], guild=None) -> tuple[str, str]:
    """Build a UX/design feedback report from specified channels. Returns (content, filename)."""
    all_messages = []
    for ch_name in channels:
        if guild:
            channel_obj = discord.utils.get(guild.text_channels, name=ch_name)
        else:
            channel_obj = discord.utils.get(bot.get_all_channels(), name=ch_name)
        if not channel_obj:
            logger.warning(f"Channel '{ch_name}' not found, skipping")
            continue
        async for msg in channel_obj.history(limit=1000, after=start, before=end, oldest_first=True):
            all_messages.append({
                'channel': ch_name,
                'author': msg.author.name,
                'content': msg.content,
                'link': msg.jump_url,
                'author_role': str(getattr(msg.author, 'top_role', 'None'))
            })
        logger.info(f"Collected messages from #{ch_name}")

    logger.info(f"Filtering {len(all_messages)} messages for design/UX relevance...")
    design_messages = await filter_design_messages(bot.azure_client, all_messages)
    logger.info(f"Found {len(design_messages)} design-related messages")

    if not design_messages:
        date_range_str = f"{start.strftime('%Y-%m-%d')} - {end.strftime('%Y-%m-%d')}"
        content = (
            "# Azure AI Foundry UX Feedback Report\n\n"
            f"**Date Range:** {date_range_str}\n\n"
            "No design-related feedback was found in the specified channels for this date range.\n"
        )
        file_name = f"ux_report-{datetime.now(timezone.utc).strftime('%Y-%m-%d_%Hh')}.md"
        return content, file_name

    logger.info("Scoring design messages for sentiment...")
    scored_messages = await score_messages(bot.azure_client, design_messages)
    stats = summarize_scores(scored_messages)

    prompt_file = Path(__file__).parent / "sys_messages" / "ux_report.txt"
    prompts = json.loads(prompt_file.read_text())

    logger.info("Generating Design Themes...")
    design_themes = await get_response(
        bot.azure_client, prompt=json.dumps(design_messages),
        system_message=prompts["design_themes"]
    )
    logger.info("Generating Design Sentiment Summary...")
    sentiment_sys = prompts["sentiment_summary"].format(**stats)
    sentiment_summary = await get_response(
        bot.azure_client, prompt=json.dumps(scored_messages),
        system_message=sentiment_sys
    )
    logger.info("Generating Actionable Items...")
    actionable_items = await get_response(
        bot.azure_client, prompt=json.dumps(scored_messages),
        system_message=prompts["actionable_items"]
    )
    logger.info("Generating Engagement Opportunities...")
    engagement = await get_response(
        bot.azure_client, prompt=json.dumps(design_messages),
        system_message=prompts["engagement_opportunities"]
    )

    date_range_str = f"{start.strftime('%Y-%m-%d')} - {end.strftime('%Y-%m-%d')}"
    content = (
        "# Azure AI Foundry UX Feedback Report\n\n"
        f"**Date Range:** {date_range_str}\n\n"
        + design_themes + "\n\n"
        + "## Sentiment Breakdown\n"
        + f"Positive: {stats['positive_pct']:.1f}%, Negative: {stats['negative_pct']:.1f}%, Neutral: {stats['neutral_pct']:.1f}%\n\n"
        + sentiment_summary + "\n\n"
        + actionable_items + "\n\n"
        + engagement
    )
    file_name = f"ux_report-{datetime.now(timezone.utc).strftime('%Y-%m-%d_%Hh')}.md"
    return content, file_name


def get_static_range(window_days: int) -> tuple[datetime, datetime]:
    """Returns (start, end) in UTC for a window ending at this week's Monday 8AM PST."""
    now_utc = datetime.now(timezone.utc)
    now_pst = now_utc.astimezone(ZoneInfo("America/Los_Angeles"))
    monday_pst = now_pst - timedelta(days=now_pst.weekday())
    anchor_pst = monday_pst.replace(hour=8, minute=0, second=0, microsecond=0)
    anchor_utc = anchor_pst.astimezone(timezone.utc)
    start_utc = anchor_utc - timedelta(days=window_days)
    return start_utc, anchor_utc


async def generate_new_report():
    """Standalone report generation for scheduled tasks."""
    start_utc, end_utc = get_static_range(14)
    content, file_name = await build_pulse_report(
        client, start_utc, end_utc, channels=REPORT_CHANNELS
    )
    write_output(file_name, content)
    logger.info(f"[Scheduler] Generated report: {file_name}")


async def main():
    """Entry point with graceful signal handling."""
    loop = asyncio.get_running_loop()

    def _signal_handler():
        logger.info('Received shutdown signal')
        loop.create_task(client.close())

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _signal_handler)

    async with client:
        await client.start(discord_token, reconnect=True)

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info('Interrupted by user')
