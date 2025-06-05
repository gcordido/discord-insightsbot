import discord 
from discord.ext import commands
import json
from datetime import datetime, timedelta, timezone
import httpx
from connections import create_client, get_response
import asyncio
from os import environ as env
from dotenv import load_dotenv

load_dotenv("./.env")
discord_channel = env.get("DISCORD_CHANNEL")
discord_guild = env.get("DISCORD_GUILD")
discord_token = env.get("DISCORD_TOKEN")

class Client(commands.Bot):
    async def on_ready(self):
        print(f'Logged on as {self.user}!')
        
        try:
            guild = discord.Object(id=discord_channel)
            synced = await self.tree.sync(guild=guild)
            print(f'Synced {len(synced)} commands to {guild.id}')
            self.azure_client = create_client()
            print('OpenAI client created successfully')
        except Exception as e:
            print(f'Failed to sync commands: {e}')
        
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
client = Client(command_prefix="!", intents=intents)

GUILD_ID = discord.Object(id=discord_channel)

@client.tree.command(name='getmessages', description='Get messages from a channel', guild=GUILD_ID)
async def getMessages(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return

    today = datetime.now().astimezone().replace(second=0, microsecond=0)
    today_str = today.strftime("%Y-%m-%dT%H:%M %Z")
    
    channel = interaction.channel
    messages = []
    async for message in channel.history(limit=1000, oldest_first=True):
                messages.append({
            'author': message.author.name,
            'content': message.content,
            'link': message.jump_url,
            'author_role': str(getattr(message.author, 'top_role', 'None'))  # safe member role
        })
    
    file_name = f'messages-{channel.name}{today_str}.json'
    with open(file_name, mode='w', encoding='utf-8') as file:
        json.dump(messages, file, ensure_ascii=False, indent=4)
    
    await interaction.response.send_message(f"Messages have been exported to {file_name}. Check your DMs!", ephemeral=True)
    await interaction.user.send(content='Here is your JSON file:', file=discord.File(file_name))

@client.tree.command(name='summarize', description='Summarize messages from the last 2 months in a channel', guild=GUILD_ID)
async def summarize(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return

    today = datetime.now(timezone.utc)
    date_range = today - timedelta(days=60)

    channel = interaction.channel
    channel_name = channel.name
    messages = []
    
    async for message in channel.history(limit=500, after=date_range, oldest_first=True):
        messages.append({'author': message.author.name, 'content': message.content})

    sys_message = (
        "Given a JSON dump from a channel in the Azure AI Discord, analyze the comments from users and extract out feedback positive and negative about Microsoft products and services.\n\n"
        "Summarize the themes of the opinions expressed here. For each theme, output a markdown header. Include direct \"quotations\" (with author attribution) where appropriate. You MUST quote directly from users when crediting them, with double quotes. Fix HTML entities. Output markdown. Go long. Include a section of quotes that illustrate opinions uncommon in the rest of the piece.\n"
        f"The title of the summary should be 'Summary of {channel_name} Channel'."
    )

    try:
        await interaction.response.defer(ephemeral=True, thinking=True)
        print("Sending request to OpenAI API...")
        response = await get_response(client.azure_client, prompt=json.dumps(messages), system_message=sys_message)
        
        file_name = f'summary-{channel.name}{today}.md'
        with open(file_name, mode='w', encoding='utf-8') as file:
            file.write(response)
        
        await interaction.followup.send(f"Summary has been exported to {file_name}. Check your DMs!", ephemeral=True)
        user = interaction.user
        await user.send(content='Here is your markdown file:', file=discord.File(file_name))
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 429:
            await interaction.followup.send("Rate limit exceeded. Please try again later.", ephemeral=True)
            await asyncio.sleep(60)  # Sleep for 60 seconds before retrying
            return
        else:
            await interaction.followup.send(f"An error occurred: {e}", ephemeral=True)
            return
        
@client.tree.command(name='analyze', description='Creates a Sentiment Analysis report for messages from the last 2 months in a channel', guild=GUILD_ID)
async def analyze(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return

    today = datetime.now(timezone.utc)
    date_range = today - timedelta(days=60)
    #create a variable for easily read date range, in the format of "April 1, 2024 - June 1, 2024" as an example
    date_range_str = f"{date_range.strftime('%B %d, %Y')} - {today.strftime('%B %d, %Y')}"

    channel = interaction.channel
    channel_name = channel.name
    messages = []
    
    async for message in channel.history(limit=500, after=date_range, oldest_first=True):
        messages.append({
            'author': message.author.name,
            'content': message.content,
            'link': message.jump_url,
            'author_role': str(getattr(message.author, 'top_role', 'None'))  # safe member role
        })

    sys_message = (
        "You will receive a JSON file containing all messages from a specific channel in the Azure AI Foundry Discord server. Each message entry includes at least a message ID, timestamp, author, and content.\n\n"
        "**Your task is to:**\n\n"
        "1. Perform a comprehensive sentiment analysis focused on **Microsoft Products** on the entire conversation dataset. You MUST ignore messages from people with the *Microsoft* author_role.\n"
        "2. Identify and showcase examples of outstanding sentiment, including some of the most positive, most negative, and mixed messages or exchanges. These must be *focused and solely* about Microsoft product and MUST NOT be from messages with author_role: Microsoft.\n"
        "3. Summarize your overall findings about the sentiment trends in the channel, focusing on product.\n"
        "4. Present the results as a neatly markdown-formatted file with a professional tone.\n"
        "5. Do NOT include any markdown codebloack delimiters, just produce the raw markdown content.\n"
        "**Markdown Format requirements:**\n"
        "- A brief executive summary section highlighting the key insights and sentiment trends.\n"
        "- A well-formatted table (or tables) showcasing the outstanding sentiment examples:\n"
        "- Columns: Message Link | Timestamp | Author | Sentiment Score | Sentiment Label | Content\n"
        "- Sort examples by sentiment strength where appropriate.\n"
        "- Use color-coded sentiment labels or icons (e.g., 👍 for positive, ⚠️ for mixed, 👎 for negative) for quick visual reference.\n"
        "- Include a concluding section with any recommendations or observations.\n\n"
        "**Example of how to present the table:**\n"
        "Message Link\tTimestamp\tAuthor\tSentiment Score\tSentiment Label\tContent\n"
        "(link)\t2024-04-25 14:32:00\tUserA\t0.95\t👍 Positive\t\"This new feature is fantastic! It really helps.\"\n"
        "(link)\t2024-04-26 09:15:12\tUserB\t-0.85\t👎 Negative\t\"I'm having lots of trouble with the setup.\"\n\n"
        "---\n\n"
        "Make sure to adjust the sentiment score scale according to your model's output, and keep the overall tone formal yet engaging.\n"
        f"The title of the report should be 'Sentiment Analysis Report for {channel_name} Channel'.\n"
        f"The title should be followed by a date range indicating the period the analysis covers. Use the value of {date_range_str}\n"
        "At the beginning of the report there should be a message stating how positive or negative the overall sentiment is with a percentage score (e.g., Overall Sentiment: 76% Positive and the number of messages analyzed."
    )

    try:
        await interaction.response.defer(ephemeral=True, thinking=True)
        print("Sending request to OpenAI API...")
        response = await get_response(client.azure_client, prompt=json.dumps(messages), system_message=sys_message)
        
        file_name = f'analysis-{channel.name}{today}.md'
        with open(file_name, mode='w', encoding='utf-8') as file:
            file.write(response)
        
        await interaction.followup.send(f"Analysis has been exported to {file_name}. Check your DMs!", ephemeral=True)
        user = interaction.user
        await user.send(content='Here is your markdown file:', file=discord.File(file_name))
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 429:
            await interaction.followup.send("Rate limit exceeded. Please try again later.", ephemeral=True)
            await asyncio.sleep(60)

client.run(discord_token)
