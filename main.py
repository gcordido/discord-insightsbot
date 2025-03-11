import discord 
from discord.ext import commands
from discord import app_commands
import csv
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
client = Client(command_prefix="!", intents=intents)

GUILD_ID = discord.Object(id=discord_channel)

@client.tree.command(name="hello", description="Say hello!", guild=GUILD_ID)
async def sayHello(interaction: discord.Interaction):
    await interaction.response.send_message("Hello!")

@client.tree.command(name='getmessages', description='Get messages from a channel', guild=GUILD_ID)
async def getMessages(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
        return

    channel = interaction.channel
    messages = []
    async for message in channel.history(limit=500, oldest_first=True):
        messages.append({'author': message.author.name, 'content': message.content})
    
    file_name = f'messages-{channel.name}.json'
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
    date_range = today - timedelta(days=30)

    channel = interaction.channel
    messages = []
    
    async for message in channel.history(limit=500, after=date_range, oldest_first=True):
        messages.append({'author': message.author.name, 'content': message.content})

    sys_message = (
        "Given a JSON dump from a channel in the Azure AI Discord, analyze the comments from users and extract out feedback positive and negative about Microsoft products and services.\n\n"
        "Summarize the themes of the opinions expressed here. For each theme, output a markdown header. Include direct \"quotations\" (with author attribution) where appropriate. You MUST quote directly from users when crediting them, with double quotes. Fix HTML entities. Output markdown. Go long. Include a section of quotes that illustrate opinions uncommon in the rest of the piece."
    )

    try:
        await interaction.response.defer(ephemeral=True, thinking=True)
        print("Sending request to OpenAI API...")
        response = await get_response(client.azure_client, prompt=json.dumps(messages), system_message=sys_message)
        
        file_name = f'summary-{channel.name}.md'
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

client.run(discord_token)
