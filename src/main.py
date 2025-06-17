import discord 
from discord.ext import commands, tasks
import json
from datetime import datetime, timedelta, timezone
import httpx
from connections import create_client, get_response
import asyncio
from os import environ as env
from dotenv import load_dotenv
from discord import app_commands  # for slash‐command parameter descriptions
import os
from pathlib import Path
from discord import File

# Directory for all generated output files
GENERATED_DIR = os.path.join(os.getcwd(), "generated_files")
os.makedirs(GENERATED_DIR, exist_ok=True)

load_dotenv("./.env")
discord_channel = env.get("DISCORD_CHANNEL")
discord_guild = env.get("DISCORD_GUILD")
discord_token = env.get("DISCORD_TOKEN")
INSIGHTS_CHANNEL_NAME = "insights"  # only allow commands in this channel

class Client(commands.Bot):
    async def on_ready(self):
        print(f'Logged on as {self.user}!')
        
        try:
            guild = discord.Object(id=discord_channel)
            synced = await self.tree.sync(guild=guild)
            print(f'Synced {len(synced)} commands to {guild.id}')
            self.azure_client = create_client()
            print('OpenAI client created successfully')
            # sentiment_task.start()  # commented out because sentiment_task is not defined
        except Exception as e:
            print(f'Failed to sync commands: {e}')
        
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
client = Client(command_prefix="!", intents=intents)

GUILD_ID = discord.Object(id=discord_channel)

@client.tree.command(name='getmessages', description='Get messages from a channel', guild=GUILD_ID)
@app_commands.describe(target="Channel to retrieve messages from")
async def getMessages(interaction: discord.Interaction, target: discord.TextChannel):
    # restrict usage to #insights channel
    if interaction.channel.name.lower() != INSIGHTS_CHANNEL_NAME:
        await interaction.response.send_message(f"This command can only be used in #{INSIGHTS_CHANNEL_NAME}.", ephemeral=True)
        return
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return

    # Acknowledge interaction to prevent timeout
    await interaction.response.defer(ephemeral=True, thinking=True)

    today = datetime.now().astimezone().replace(second=0, microsecond=0)
    today_str = today.strftime("%Y-%m-%dT%H:%M %Z")
    
    channel = target
    messages = []
    async for message in channel.history(limit=1000, oldest_first=True):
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

@client.tree.command(name='summarize', description='Summarize messages from the last 2 months in a channel', guild=GUILD_ID)
@app_commands.describe(target="Channel to summarize")
async def summarize(interaction: discord.Interaction, target: discord.TextChannel):
    # restrict usage to #insights channel
    if interaction.channel.name.lower() != INSIGHTS_CHANNEL_NAME:
        await interaction.response.send_message(f"This command can only be used in #{INSIGHTS_CHANNEL_NAME}.", ephemeral=True)
        return
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return

    today = datetime.now(timezone.utc)
    date_range = today - timedelta(days=60)

    channel = target
    channel_name = channel.name
    messages = []
    
    async for message in channel.history(limit=500, after=date_range, oldest_first=True):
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
        
@client.tree.command(name='analyze', description='Creates a Sentiment Analysis report for messages from the last 2 months in a channel', guild=GUILD_ID)
@app_commands.describe(target="Channel to analyze")
async def analyze(interaction: discord.Interaction, target: discord.TextChannel):  # allow choosing a channel
    # restrict slash invocation to #insights channel
    if interaction.channel.name.lower() != INSIGHTS_CHANNEL_NAME:
        await interaction.response.send_message(f"This command can only be used in #{INSIGHTS_CHANNEL_NAME}.", ephemeral=True)
        return
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return

    today = datetime.now(timezone.utc)
    date_range = today - timedelta(days=60)
    #create a variable for easily read date range, in the format of "April 1, 2024 - June 1, 2024" as an example
    date_range_str = f"{date_range.strftime('%B %d, %Y')} - {today.strftime('%B %d, %Y')}"

    channel = target  # use the passed‐in channel
    channel_name = channel.name
    messages = []
    
    async for message in channel.history(limit=500, after=date_range, oldest_first=True):
        messages.append({
            'author': message.author.name,
            'content': message.content,
            'link': message.jump_url,
            'author_role': str(getattr(message.author, 'top_role', 'None'))  # safe member role
        })

    sys_path = Path(__file__).parent / "sys_messages" / "analyze.txt"
    sys_message = sys_path.read_text().format(channel_name=channel_name, date_range_str=date_range_str)

    try:
        await interaction.response.defer(ephemeral=True, thinking=True)
        print("Sending request to OpenAI API...")
        response = await get_response(client.azure_client, prompt=json.dumps(messages), system_message=sys_message)
        
        file_name = f'analysis-{channel.name}{today}.md'
        file_path = os.path.join(GENERATED_DIR, file_name)
        with open(file_path, mode='w', encoding='utf-8') as file:
            file.write(response)
        
        await interaction.followup.send(content='Here is your markdown file:', file=discord.File(file_path), ephemeral=True)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 429:
            await interaction.followup.send("Rate limit exceeded. Please try again later.", ephemeral=True)
            await asyncio.sleep(60)

@client.tree.command(name='report', description='Generates a report for a group of channels', guild=GUILD_ID)
async def report(interaction: discord.Interaction):
    # restrict usage to #insights channel
    if interaction.channel.name.lower() != INSIGHTS_CHANNEL_NAME:
        await interaction.response.send_message(f"This command can only be used in #{INSIGHTS_CHANNEL_NAME}.", ephemeral=True)
        return
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message(f"You do not have permission to use this command.", ephemeral=True)
        return

    # acknowledge the interaction immediately to avoid expiration
    await interaction.response.defer(ephemeral=True, thinking=True)

    # gather messages from specified channels for the last 60 days
    today = datetime.now(timezone.utc)
    date_range = today - timedelta(days=60)
    channels_to_report = [
        "ai-foundry-general-discussions",
        "ai-agents",
        "foundry-local",
        "sk-dotnet",
        "sk-python"
    ]
    all_messages = []
    for ch_name in channels_to_report:
        channel_obj = discord.utils.get(interaction.guild.text_channels, name=ch_name)
        if channel_obj:
            async for message in channel_obj.history(limit=500, after=date_range, oldest_first=True):
                all_messages.append({
                    'channel': ch_name,
                    'author': message.author.name,
                    'content': message.content,
                    'link': message.jump_url,
                    'author_role': str(getattr(message.author, 'top_role', 'None'))
                })

    sys_path = Path(__file__).parent / "sys_messages" / "report.txt"
    sys_message = sys_path.read_text()

    try:
        print("Sending request to OpenAI API for report...")
        response = await get_response(client.azure_client, prompt=json.dumps(all_messages), system_message=sys_message)

        file_name = f"report-{today.strftime('%Y-%m-%d')}.md"
        file_path = os.path.join(GENERATED_DIR, file_name)
        with open(file_path, mode='w', encoding='utf-8') as file:
            file.write(response)

        await interaction.followup.send(content='Here is your markdown file:', file=discord.File(file_path), ephemeral=True)
        
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 429:
            await interaction.followup.send("Rate limit exceeded. Please try again later.", ephemeral=True)
            await asyncio.sleep(60)

@client.tree.command(name='cat-report', description='Generates a report following categories established by the Foundry team', guild=GUILD_ID)
async def cat_report(interaction: discord.Interaction):
    # restrict usage to #insights channel
    if interaction.channel.name.lower() != INSIGHTS_CHANNEL_NAME:
        await interaction.response.send_message(f"This command can only be used in #{INSIGHTS_CHANNEL_NAME}.", ephemeral=True)
        return
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message(f"You do not have permission to use this command.", ephemeral=True)
        return

    # acknowledge the interaction immediately to avoid expiration
    await interaction.response.defer(ephemeral=True, thinking=True)

    # gather messages from specified channels for the last 60 days
    today = datetime.now(timezone.utc)
    date_range = today - timedelta(days=60)
    channels_to_report = [
        "ai-foundry-general-discussions",
        "ai-agents",
        "foundry-local",
        "sk-dotnet",
        "sk-python"
    ]
    all_messages = []
    for ch_name in channels_to_report:
        channel_obj = discord.utils.get(interaction.guild.text_channels, name=ch_name)
        if channel_obj:
            async for message in channel_obj.history(limit=500, after=date_range, oldest_first=True):
                all_messages.append({
                    #Add context to what channels are, be explicit and explain what each object means
                    'channel': ch_name,
                    'author': message.author.name,
                    'content': message.content,
                    'link': message.jump_url,
                    'author_role': str(getattr(message.author, 'top_role', 'None'))
                })
    # Provide context about what each section covers (what encompasses Foundry Experiences, Agent Service, etc.)
    # system prompt for consolidated report
    sys_path = Path(__file__).parent / "sys_messages" / "cat_report.txt"
    sys_message = sys_path.read_text()

    #Generating reports by parts, instead of one shot
    try:
        print("Sending request to OpenAI API for report...")
        response = await get_response(client.azure_client, prompt=json.dumps(all_messages), system_message=sys_message)

        file_name = f"report-{today.strftime('%Y-%m-%d')}.md"
        file_path = os.path.join(GENERATED_DIR, file_name)
        with open(file_path, mode='w', encoding='utf-8') as file:
            file.write(response)

        await interaction.followup.send(content='Here is your markdown file:', file=discord.File(file_path), ephemeral=True)
        
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 429:
            await interaction.followup.send("Rate limit exceeded. Please try again later.", ephemeral=True)
            await asyncio.sleep(60)

# Scheduled background task for daily sentiment analysis
# @tasks.loop(weeks=1)
# async def sentiment_task():
#     await client.wait_until_ready()
#     # gather messages from the same channels as report and cat-report
#     channels_to_report = [
#         "ai-foundry-general-discussions",
#         "ai-agents",
#         "foundry-local",
#         "sk-dotnet",
#         "sk-python"
#     ]
#     do not use now
#     today = datetime.now(timezone.utc)
#     date_range = today - timedelta(days=7)
#     all_messages = []
#     for ch_name in channels_to_report:
#         chan = discord.utils.get(client.get_all_channels(), name=ch_name)
#         if not chan:
#             print(f"Channel {ch_name} not found.")
#             continue
#         async for message in chan.history(limit=500, after=date_range, oldest_first=True):
#             all_messages.append({
#                 'channel': ch_name,
#                 'author': message.author.name,
#                 'content': message.content,
#                 'link': message.jump_url,
#                 'timestamp': message.created_at.isoformat()
#             })
#     sys_message = (
#         "You will receive a JSON array of message entries from multiple channels. For each entry, output a JSON object with fields: 'channel', 'link', 'timestamp', 'author', 'sentiment_score' where sentiment_score is between -1 (negative) and 1 (positive). Respond with a JSON array only."
#     )
#     try:
#         response = await get_response(client.azure_client, prompt=json.dumps(all_messages), system_message=sys_message)
#         sentiment_data = json.loads(response)
#         file_name = f"daily_sentiment_{today.strftime('%Y-%m-%d')}.json"
#         with open(file_name, 'w', encoding='utf-8') as f:
#             json.dump(sentiment_data, f, ensure_ascii=False, indent=4)
#         print(f"Saved sentiment data to {file_name}")
#     except Exception as e:
#         print(f"Sentiment task failed: {e}")

client.run(discord_token)
