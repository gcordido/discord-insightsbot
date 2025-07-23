import discord 
from discord.ext import commands, tasks
import json
from datetime import datetime, timedelta, timezone
import httpx
from connections import create_client, get_response
from zoneinfo import ZoneInfo  # for timezone handling
import asyncio
from os import environ as env
from dotenv import load_dotenv
from discord import app_commands  # for slash‐command parameter descriptions
import os
from pathlib import Path
from discord import File
from sentiment import score_messages, summarize_scores
from azure.storage.blob import BlobServiceClient
from azure.core.exceptions import ResourceExistsError
import logging

# Directory for all generated output files
GENERATED_DIR = os.path.join(os.getcwd(), "generated_files")
os.makedirs(GENERATED_DIR, exist_ok=True)

load_dotenv("./.env")
discord_channel = env.get("DISCORD_CHANNEL")
discord_guild = env.get("DISCORD_GUILD")
discord_token = env.get("DISCORD_TOKEN")
azure_conn_str = env.get("AZURE_STORAGE_CONNECTION_STRING")
azure_container = env.get("AZURE_STORAGE_CONTAINER_NAME")
azure_blob_name = env.get("AZURE_STORAGE_BLOB_NAME", "bot.log")
INSIGHTS_CHANNEL_NAME = "insights"  # only allow commands in this channel

class Client(commands.Bot):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.append_blob_client = None
        
    async def on_ready(self):
        print(f'Logged on as {self.user}!')
        # Sync slash commands
        try:
            guild = discord.Object(id=discord_channel)
            synced = await self.tree.sync(guild=guild)
            print(f'Synced {len(synced)} commands to {guild.id}')
        except Exception as e:
            print(f'Command sync failed: {e}')

        # Initialize OpenAI client
        try:
            self.azure_client = create_client()
            print('OpenAI client created successfully')
        except Exception as e:
            print(f'OpenAI client init failed: {e}')

        # Setup Azure Append Blob for logging in background to avoid blocking
        if azure_conn_str and azure_container:
            asyncio.create_task(self._init_azure_blob())
        else:
            print('Skipping Azure blob logging: missing STORAGE_CONNECTION_STRING or CONTAINER_NAME')
    
    async def _init_azure_blob(self):
        """Initialize Azure Blob Storage in background to avoid blocking the event loop"""
        try:
            loop = asyncio.get_event_loop()
            # Run Azure initialization in executor to avoid blocking
            await loop.run_in_executor(None, self._setup_azure_blob)
            print('Azure blob logging initialized')
        except ValueError:
            print('Skipping Azure blob logging due to invalid connection string')
        except Exception as e:
            print(f'Azure blob logging initialization failed: {e}')
    
    def _setup_azure_blob(self):
        """Synchronous Azure Blob setup to be run in executor"""
        blob_service = BlobServiceClient.from_connection_string(azure_conn_str)
        container_client = blob_service.get_container_client(azure_container)
        try:
            container_client.create_container()
        except ResourceExistsError:
            pass
        self.append_blob_client = container_client.get_append_blob_client(azure_blob_name)
        try:
            self.append_blob_client.create_append_blob()
        except ResourceExistsError:
            pass

    async def log_to_blob(self, message: str):
        """Append a log message to the Azure append blob."""
        if self.append_blob_client is None:
            print("Azure blob client not initialized, skipping log")
            return
        try:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, lambda: self.append_blob_client.append_block(message.encode('utf-8')))
        except Exception as e:
            print(f"Failed to log to blob: {e}")

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
client = Client(command_prefix="!", intents=intents)

GUILD_ID = discord.Object(id=discord_channel)

@client.tree.command(name='getmessages', description='Get messages from a channel in a JSON format', guild=GUILD_ID)
@app_commands.describe(target="Channel to retrieve messages from", date_range="Optional date range 'MM-DD-YYYY to MM-DD-YYYY' (e.g., '06-01-2025 to 06-30-2025')")
async def getMessages(interaction: discord.Interaction, target: discord.TextChannel, date_range: str = None):
    # restrict usage to #insights channel
    if interaction.channel.name.lower() != INSIGHTS_CHANNEL_NAME:
        await interaction.response.send_message(f"This command can only be used in #{INSIGHTS_CHANNEL_NAME}.", ephemeral=True)
        return
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return

    # Acknowledge interaction to prevent timeout
    await interaction.response.defer(ephemeral=True, thinking=True)

    today = datetime.now(timezone.utc)
    # Determine start and end based on optional date_range or default 60 days
    if date_range:
        try:
            start_str, end_str = date_range.split(" to ")
            start_date = datetime.strptime(start_str.strip(), "%m-%d-%Y").replace(tzinfo=timezone.utc)
            end_date = datetime.strptime(end_str.strip(), "%m-%d-%Y").replace(tzinfo=timezone.utc).replace(hour=23, minute=59, second=59)
        except ValueError:
            await interaction.followup.send("Invalid date range format. Use 'MM-DD-YYYY to MM-DD-YYYY'", ephemeral=True)
            return
    else:
        start_date = today - timedelta(days=60)
        end_date = today
    today_str = end_date.strftime("%Y-%m-%d")

    channel = target
    messages = []
    async for message in channel.history(limit=1000, after=start_date, before=end_date, oldest_first=True):
                messages.append({
            'author': message.author.name,
            'content': message.content,
            'link': message.jump_url,
            'author_role': str(getattr(message.author, 'top_role', 'None'))  # safe member role
        })
    
    file_name = f'messages-{channel.name}{today_str}.json'
    file_path = os.path.join(GENERATED_DIR, file_name)
    with open(file_path, mode='w', encoding='utf-8') as file:
        json.dump(messages, file, ensure_ascii=False, indent=4)
    
    await interaction.followup.send(content='Here is your JSON file:', file=discord.File(file_path), ephemeral=True)

@client.tree.command(name='summarize', description='Summarize messages in a channel over a date range', guild=GUILD_ID)
@app_commands.describe(target="Channel to summarize", date_range="Optional date range in format 'MM-DD-YYYY to MM-DD-YYYY' (e.g., '06-01-2025 to 06-30-2025')")
async def summarize(interaction: discord.Interaction, target: discord.TextChannel, date_range: str = None):
    # restrict usage to #insights channel
    if interaction.channel.name.lower() != INSIGHTS_CHANNEL_NAME:
        await interaction.response.send_message(f"This command can only be used in #{INSIGHTS_CHANNEL_NAME}.", ephemeral=True)
        return
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return

    today = datetime.now(timezone.utc)
    # Determine start/end based on optional date_range or default 60 days
    if date_range:
        try:
            start_str, end_str = date_range.split(" to ")
            start_date = datetime.strptime(start_str.strip(), "%m-%d-%Y").replace(tzinfo=timezone.utc)
            end_date = datetime.strptime(end_str.strip(), "%m-%d-%Y").replace(tzinfo=timezone.utc).replace(hour=23, minute=59, second=59)
        except ValueError:
            await interaction.followup.send("Invalid date range format. Use 'MM-DD-YYYY to MM-DD-YYYY'", ephemeral=True)
            return
    else:
        start_date = today - timedelta(days=60)
        end_date = today

    channel = target
    channel_name = channel.name
    messages = []
    
    async for message in channel.history(limit=1000, after=start_date, before=end_date, oldest_first=True):
        messages.append({'author': message.author.name, 'content': message.content})

    sys_path = Path(__file__).parent / "sys_messages" / "summarize.txt"
    sys_message = sys_path.read_text().format(channel_name=channel_name)

    try:
        await interaction.response.defer(ephemeral=True, thinking=True)
        print("Sending request to OpenAI API...")
        response = await get_response(client.azure_client, prompt=json.dumps(messages), system_message=sys_message)
        
        file_name = f'summary-{channel.name}{today}.md'
        file_path = os.path.join(GENERATED_DIR, file_name)
        with open(file_path, mode='w', encoding='utf-8') as file:
            file.write(response)
        
        await interaction.followup.send(content='Here is your markdown file:', file=discord.File(file_path), ephemeral=True)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 429:
            await interaction.followup.send("Rate limit exceeded. Please try again later.", ephemeral=True)
            await asyncio.sleep(60)  # Sleep for 60 seconds before retrying
            return
        else:
            await interaction.followup.send(f"An error occurred: {e}", ephemeral=True)
            return
        
@client.tree.command(name='analyze', description='Creates a Sentiment Analysis report for messages over a date range in a channel', guild=GUILD_ID)
@app_commands.describe(target="Channel to analyze", date_range="Optional date range in format 'MM-DD-YYYY to MM-DD-YYYY'")
async def analyze(interaction: discord.Interaction, target: discord.TextChannel, date_range: str = None):  # allow choosing a channel and custom range
    # restrict slash invocation to #insights channel
    if interaction.channel.name.lower() != INSIGHTS_CHANNEL_NAME:
        await interaction.response.send_message(f"This command can only be used in #{INSIGHTS_CHANNEL_NAME}.", ephemeral=True)
        return
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return

    today = datetime.now(timezone.utc)
    # Determine start and end based on optional date_range or default 60 days
    if date_range:
        try:
            start_str, end_str = date_range.split(" to ")
            start_date = datetime.strptime(start_str.strip(), "%m-%d-%Y").replace(tzinfo=timezone.utc)
            end_date = datetime.strptime(end_str.strip(), "%m-%d-%Y").replace(tzinfo=timezone.utc).replace(hour=23, minute=59, second=59)
        except ValueError:
            await interaction.followup.send("Invalid date range format. Use 'MM-DD-YYYY to MM-DD-YYYY'", ephemeral=True)
            return
    else:
        start_date = today - timedelta(days=60)
        end_date = today
    # human-friendly date range string
    date_range_str = f"{start_date.strftime('%B %d, %Y')} - {end_date.strftime('%B %d, %Y')}"

    channel = target  # use the passed‐in channel
    channel_name = channel.name
    messages = []
    
    async for message in channel.history(limit=1000, after=start_date, before=end_date, oldest_first=True):
        messages.append({'author': message.author.name, 'content': message.content})

    sys_path = Path(__file__).parent / "sys_messages" / "analyze.txt"
    sys_message = sys_path.read_text().format(channel_name=channel_name, date_range_str=date_range_str)

    try:
        await interaction.response.defer(ephemeral=True, thinking=True)
        print("Sending request to OpenAI API...")
        # Step A: Score messages and calculate sentiment statistics
        scored_messages = await score_messages(client.azure_client, messages)
        stats = summarize_scores(scored_messages)
        # Step B: Generate AI-driven analysis using scored messages
        response = await get_response(
            client.azure_client,
            prompt=json.dumps(scored_messages),
            system_message=sys_message
        )
        # Step C: Prepend a sentiment breakdown section
        breakdown = (
            "## Sentiment Breakdown\n"
            f"Positive: {stats['positive_pct']:.1f}%, Negative: {stats['negative_pct']:.1f}%, Neutral: {stats['neutral_pct']:.1f}%\n\n"
        )
        content = breakdown + response
        # Write combined markdown to file
        file_name = f'analysis-{channel.name}{today}.md'
        file_path = os.path.join(GENERATED_DIR, file_name)
        with open(file_path, mode='w', encoding='utf-8') as file:
            file.write(content)
        await interaction.followup.send(content='Here is your markdown file:', file=discord.File(file_path), ephemeral=True)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 429:
            await interaction.followup.send("Rate limit exceeded. Please try again later.", ephemeral=True)
            await asyncio.sleep(60)


@client.tree.command(name='sentiment', description='Generates a sentiment analysis report over a date range in a channel', guild=GUILD_ID)
@app_commands.describe(target="Channel to analyze", date_range="Optional date range in format 'MM-DD-YYYY to MM-DD-YYYY'")
async def get_sentiment(interaction: discord.Interaction, target: discord.TextChannel, date_range: str = None):
    # restrict usage to #insights channel
    if interaction.channel.name.lower() != INSIGHTS_CHANNEL_NAME:
        await interaction.response.send_message(f"This command can only be used in #{INSIGHTS_CHANNEL_NAME}.", ephemeral=True)
        return
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return

    today = datetime.now(timezone.utc)
    # Determine start/end based on optional date_range or default 60 days
    if date_range:
        try:
            start_str, end_str = date_range.split(" to ")
            start_date = datetime.strptime(start_str.strip(), "%m-%d-%Y").replace(tzinfo=timezone.utc)
            end_date = datetime.strptime(end_str.strip(), "%m-%d-%Y").replace(tzinfo=timezone.utc).replace(hour=23, minute=59, second=59)
        except ValueError:
            await interaction.followup.send("Invalid date range format. Use 'MM-DD-YYYY to MM-DD-YYYY'", ephemeral=True)
            return
    else:
        start_date = today - timedelta(days=60)
        end_date = today

    channel = target  # use the passed‐in channel
    channel_name = channel.name
    messages = []
    # gather messages from the specified channel, then run score_messages over them
    async for message in channel.history(limit=1000, after=start_date, before=end_date, oldest_first=True):
        messages.append({
            'author': message.author.name,
            'content': message.content,
            'link': message.jump_url,
            'author_role': str(getattr(message.author, 'top_role', 'None'))  # safe member role
        })
    # score messages using the sentiment analysis function
    try:
        await interaction.response.defer(ephemeral=True, thinking=True)
        print("Scoring messages for sentiment analysis...")
        scored_messages = await score_messages(client.azure_client, messages)

        # Write scored messages to JSON
        file_name = f'sentiment-{channel.name}{today}.json'
        file_path = os.path.join(GENERATED_DIR, file_name)
        with open(file_path, mode='w', encoding='utf-8') as file:
            json.dump(scored_messages, file, ensure_ascii=False, indent=4)
        await interaction.followup.send(content='Here is your sentiment-scored JSON file:', file=discord.File(file_path), ephemeral=True)

    except httpx.HTTPStatusError as e:
        if e.response.status_code == 429:
            await interaction.followup.send("Rate limit exceeded. Please try again later.", ephemeral=True)
            await asyncio.sleep(60)


@client.tree.command(name='new_report', description='Generates a sentiment analysis report for a group of channels', guild=GUILD_ID)
@app_commands.describe(date_range="Optional date range in format 'MM-DD-YYYY to MM-DD-YYYY' (e.g., '06-01-2025 to 06-30-2025')")
async def report_fix(interaction: discord.Interaction, date_range: str = None):
    # restrict usage to #insights channel
    if interaction.channel.name.lower() != INSIGHTS_CHANNEL_NAME:
        await interaction.response.send_message(f"This command can only be used in #{INSIGHTS_CHANNEL_NAME}.", ephemeral=True)
        return
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message(f"You do not have permission to use this command.", ephemeral=True)
        return

    # acknowledge the interaction immediately to avoid expiration
    await interaction.response.defer(ephemeral=True, thinking=True)

    # Parse date range if provided, otherwise use default static range
    if date_range:
        try:
            # Parse the date range string "MM-DD-YYYY to MM-DD-YYYY"
            start_str, end_str = date_range.split(" to ")
            start_date = datetime.strptime(start_str.strip(), "%m-%d-%Y").replace(tzinfo=timezone.utc)
            end_date = datetime.strptime(end_str.strip(), "%m-%d-%Y").replace(tzinfo=timezone.utc)
            # Make end_date inclusive by setting to end of day
            end_date = end_date.replace(hour=23, minute=59, second=59)
            start_utc, end_utc = start_date, end_date
        except ValueError:
            await interaction.followup.send("Invalid date range format. Use 'MM-DD-YYYY to MM-DD-YYYY' (e.g., '06-01-2025 to 06-30-2025')", ephemeral=True)
            return
    else:
        # static weekly window for report: from this week's Monday 8AM PST minus 14 days to Monday 8AM PST
        start_utc, end_utc = get_static_range(14)
    
    date_range_start = start_utc
    today = end_utc
    channels_to_report = [
        "ai-foundry-general-discussion",
        "ai-agents",
        "foundry-local",
        "sk-dotnet",
        "sk-python"
    ]
    all_messages = []
    for ch_name in channels_to_report:
        channel_obj = discord.utils.get(interaction.guild.text_channels, name=ch_name)
        if channel_obj:
            async for message in channel_obj.history(limit=1000, after=date_range_start, before=today, oldest_first=True):
                all_messages.append({
                    'channel': ch_name,
                    'author': message.author.name,
                    'content': message.content,
                    'link': message.jump_url,
                    'author_role': str(getattr(message.author, 'top_role', 'None'))
                })

    # Step 1: Score messages for sentiment
    scored_messages = await score_messages(client.azure_client, all_messages)
    # Step 2: Calculate sentiment breakdown statistics
    stats = summarize_scores(scored_messages)
    # Step 3: Load prompts for each report section
    prompt_file = Path(__file__).parent / "sys_messages" / "new_report.txt"
    prompts = json.loads(prompt_file.read_text())
    try:
        # Step 4: Generate Key Takeaways
        print("Generating Key Takeaways...")
        key_takeaways = await get_response(
            client.azure_client,
            prompt=json.dumps(all_messages),
            system_message=prompts["key_takeaways"]
        )
        # Step 5: Generate Sentiment Summary
        print("Generating Sentiment Summary...")
        sentiment_sys = prompts["sentiment_summary"].format(**stats)
        sentiment_summary = await get_response(
            client.azure_client,
            prompt=json.dumps(scored_messages),
            system_message=sentiment_sys
        )
        # Step 6: Generate Opportunities
        print("Generating Opportunities...")
        opportunities = await get_response(
            client.azure_client,
            prompt=json.dumps(all_messages),
            system_message=prompts["opportunities"]
        )
        # Build full report content
        date_range_str = f"{date_range_start.strftime('%Y-%m-%d')} - {today.strftime('%Y-%m-%d')}"
        title = "# Azure AI Foundry Discord Pulse Report\n\n"
        subheader = f"**Date Range:** {date_range_str}\n\n"
        content = (
            title + subheader + key_takeaways + "\n\n" +
            "## Sentiment Breakdown\n" +
            f"Positive: {stats['positive_pct']:.1f}%, Negative: {stats['negative_pct']:.1f}%, Neutral: {stats['neutral_pct']:.1f}%\n\n" +
            sentiment_summary + "\n\n" + opportunities
        )
        # Write and send report
        file_name = f"new_report-{datetime.now(timezone.utc).strftime('%Y-%m-%d_%Hh')}.md"
        file_path = os.path.join(GENERATED_DIR, file_name)
        with open(file_path, mode='w', encoding='utf-8') as file:
            file.write(content)
        await interaction.followup.send(content='Here is your report:', file=discord.File(file_path), ephemeral=True)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 429:
            await interaction.followup.send("Rate limit exceeded. Please try again later.", ephemeral=True)
            await asyncio.sleep(60)

def get_static_range(window_days: int):
    """
    Returns (start_datetime, end_datetime) in UTC for a fixed window ending at this week's Monday 8AM PST,
    and starting window_days before that.
    """
    now_utc = datetime.now(timezone.utc)
    now_pst = now_utc.astimezone(ZoneInfo("America/Los_Angeles"))
    # weekday(): Monday=0
    monday_pst = now_pst - timedelta(days=now_pst.weekday())
    anchor_pst = monday_pst.replace(hour=8, minute=0, second=0, microsecond=0)
    anchor_utc = anchor_pst.astimezone(timezone.utc)
    start_utc = anchor_utc - timedelta(days=window_days)
    return start_utc, anchor_utc

# helper to run new_report logic without interaction
async def generate_new_report():
    start_utc, end_utc = get_static_range(14)
    date_range = start_utc
    today = end_utc
    channels_to_report = [
        "ai-foundry-general-discussion",
        "ai-agents",
        "foundry-local",
        "sk-dotnet",
        "sk-python"
    ]
    all_messages = []
    for ch_name in channels_to_report:
        chan = discord.utils.get(client.get_all_channels(), name=ch_name)
        if not chan:
            print(f"Channel {ch_name} not found.")
            continue
        async for message in chan.history(limit=1000, after=date_range, before=today, oldest_first=True):
            all_messages.append({
                'channel': ch_name,
                'author': message.author.name,
                'content': message.content,
                'link': message.jump_url,
                'author_role': str(getattr(message.author, 'top_role', 'None'))
            })
    scored_messages = await score_messages(client.azure_client, all_messages)
    stats = summarize_scores(scored_messages)
    prompts = json.loads((Path(__file__).parent / "sys_messages" / "new_report.txt").read_text())
    # generate sections
    key_takeaways = await get_response(client.azure_client, prompt=json.dumps(all_messages), system_message=prompts["key_takeaways"])
    sentiment_sys = prompts["sentiment_summary"].format(**stats)
    sentiment_summary = await get_response(client.azure_client, prompt=json.dumps(scored_messages), system_message=sentiment_sys)
    opportunities = await get_response(client.azure_client, prompt=json.dumps(all_messages), system_message=prompts["opportunities"])
    # assemble content
    date_range_str = f"{date_range.strftime('%Y-%m-%d')} - {today.strftime('%Y-%m-%d')}"
    title = "# Azure AI Foundry Discord Pulse Report\n\n"
    subheader = f"**Date Range:** {date_range_str}\n\n"
    content = (
        title + subheader + key_takeaways + "\n\n" +
        "## Sentiment Breakdown\n" +
        f"Positive: {stats['positive_pct']:.1f}%, Negative: {stats['negative_pct']:.1f}%, Neutral: {stats['neutral_pct']:.1f}%\n\n" +
        sentiment_summary + "\n\n" + opportunities
    )
    file_name = f"automated_report-{datetime.now(timezone.utc).strftime('%Y-%m-%d_%Hh%M%S')}.md"
    file_path = os.path.join(GENERATED_DIR, file_name)
    with open(file_path, mode='w', encoding='utf-8') as f:
        f.write(content)
    print(f"[Scheduler] Generated report: {file_path}")

# # background task every 30 seconds
# @tasks.loop(seconds=180)
# async def report_task():
#     await client.wait_until_ready()
#     await generate_new_report()

# @client.before_invoke
# async def log_invocation(ctx):
#     user = f"{ctx.author.name}#{ctx.author.discriminator}"
#     cmd = ctx.command.qualified_name
#     timestamp = datetime.now(timezone.utc).isoformat()
#     log_line = f"{timestamp} {user} → {cmd}\n"
#     logging.info(log_line)
#     await client.log_to_blob(log_line)

client.run(discord_token)
