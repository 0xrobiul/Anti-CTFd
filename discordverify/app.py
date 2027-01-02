import discord
from discord.ext import commands
from discord import app_commands
import requests
import os
import logging

# Set up logging
logging.basicConfig(level=logging.INFO)

# Initialize the bot with intents
intents = discord.Intents.default()
intents.guilds = True
intents.members = True
bot = commands.Bot(command_prefix="!", intents=intents)

# CTFd API URL
CTFD_INSTANCE = os.getenv('CTFD_INSTANCE', 'http://localhost').rstrip('/')
CTFD_API_URL = f"{CTFD_INSTANCE}/api/v1/users/me"

# Discord Bot Token
DISCORD_BOT_TOKEN = os.getenv('DISCORD_BOT_TOKEN')

# Role name for verification
VERIFIED_ROLE_NAME = "Verified"
DELETE_TOKEN = "\n\n**Now delete this access token** in CTFd under Settings > Access Tokens. It isn't needed anymore, and anyone who has it can use your account."

# Syncing commands to Discord
@bot.event
async def on_ready():
    await bot.tree.sync()  # Sync the command tree with Discord
    logging.info(f'Bot is ready. Logged in as {bot.user}')

# Verify Slash Command
@bot.tree.command(name="verify", description="Verify yourself with your CTFd access token.")
@app_commands.describe(token="Your CTFd access token")
async def verify(interaction: discord.Interaction, token: str):
    # Ensure token is provided
    if not token:
        await interaction.response.send_message("Please provide your CTFd access token.", ephemeral=True)
        return

    # Send request to CTFd API with the user's token
    headers = {
        'Authorization': f'Token {token}',
        'Content-Type': 'application/json'
    }

    try:
        response = requests.get(CTFD_API_URL, headers=headers)

        # Check if the API response is successful
        if response.status_code == 200:
            data = response.json()
            
            if data.get("success"):
                # Extract the username from the response
                username = data["data"]["name"]

                # Change the user's Discord nickname
                member = interaction.guild.get_member(interaction.user.id)
                if member:
                    await member.edit(nick=username)

                    # Assign the Verified role
                    verified_role = discord.utils.get(interaction.guild.roles, name=VERIFIED_ROLE_NAME)
                    if verified_role:
                        await member.add_roles(verified_role)
                        await interaction.response.send_message(f"Verification successful! Your Discord nickname has been changed to '{username}' and you have been given the '{VERIFIED_ROLE_NAME}' role.{DELETE_TOKEN}", ephemeral=True)
                    else:
                        await interaction.response.send_message(f"Verification successful! Your Discord nickname has been changed to '{username}', but the 'Verified' role was not found.{DELETE_TOKEN}", ephemeral=True)
                else:
                    await interaction.response.send_message("Failed to update your nickname. Please try again.", ephemeral=True)
            else:
                await interaction.response.send_message("Invalid token or user data. Please try again with a valid token.", ephemeral=True)
        else:
            await interaction.response.send_message("Failed to verify your token. Please check and try again.", ephemeral=True)
            logging.error(f"CTFd API error: {response.status_code} - {response.text}")
    except requests.exceptions.RequestException as e:
        await interaction.response.send_message("An error occurred while verifying your token. Please try again later.", ephemeral=True)
        logging.error(f"Request exception: {e}")
    except discord.Forbidden:
        await interaction.response.send_message("I don't have permission to change your nickname or assign roles.", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message("An unexpected error occurred.", ephemeral=True)
        logging.error(f"Unexpected error: {e}")

# Start the bot
if __name__ == "__main__":
    bot.run(DISCORD_BOT_TOKEN)
