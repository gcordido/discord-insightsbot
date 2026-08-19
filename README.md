# Discord Insights Bot

A Discord bot that extracts community feedback from the Microsoft Azure AI Foundry Discord server, generates AI-powered summaries and sentiment reports, and uploads outputs to Azure Blob Storage.

## Architecture

<p align="center">
  <img src="assets/architecture_diagram.png" alt="Architecture Diagram" width="700">
</p>

**Core flow:** Discord slash command → fetch channel messages → call Azure OpenAI for analysis → upload result to Azure Blob Storage → return as Discord file attachment.

### Project Structure

```
src/
├── main.py              # Bot entrypoint, slash commands, shared helpers, Client class
├── connections.py        # Azure OpenAI client factory + get_response() wrapper
├── sentiment.py          # Sentiment scoring (batched + fallback) and score aggregation
└── sys_messages/         # System prompt .txt files loaded at module level
tests/
└── test_helpers.py       # pytest tests for helpers, sentiment, and UX filter
```

## Commands

All slash commands must be invoked in the `#insights` channel and require the **Manage Messages** permission.

| Command | Parameters | Output | Description |
|---------|-----------|--------|-------------|
| `/getmessages` | `target`, `date_range?` | JSON | Raw message export from a single channel |
| `/summarize` | `target`, `date_range?` | Markdown | AI-generated theme summary of a single channel |
| `/analyze` | `target`, `date_range?` | Markdown | Sentiment scoring + AI analysis of a single channel |
| `/sentiment` | `target`, `date_range?` | JSON | Raw sentiment-scored message export |
| `/new_report` | `date_range?` | Markdown | Multi-channel pulse report (Key Takeaways, Sentiment, Opportunities) |
| `/ux_report` | `date_range?` | Markdown | Multi-channel UX/design feedback report |

- **`target`** — The Discord text channel to process.
- **`date_range`** — Optional, format: `MM-DD-YYYY to MM-DD-YYYY`. Defaults to a 60-day window for single-channel commands, or a 14-day static window (ending Monday 8 AM PST) for multi-channel reports.

## Setup

### Prerequisites

- Python 3.13+
- Azure OpenAI resource
- Azure Blob Storage account
- Discord bot token with Message Content and Server Members intents

### Environment Variables

Copy `.env.sample` to `.env` and fill in the values:

```bash
cp .env.sample .env
```

| Variable | Description |
|----------|-------------|
| `DISCORD_TOKEN` | Discord bot token |
| `DISCORD_GUILD` | Discord server (guild) ID |
| `AZURE_OPENAI_API_KEY` | Azure OpenAI API key |
| `AZURE_OPENAI_API_BASE` | Azure OpenAI endpoint URL |
| `AZURE_OPENAI_API_MODEL` | Deployment model name |
| `AZURE_STORAGE_CONNECTION_STRING` | Azure Blob Storage connection string |
| `AZURE_STORAGE_CONTAINER_NAME` | Blob container name (default: `generated-files`) |

### Run Locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python3 src/main.py
```

### Run with Docker

```bash
docker build -t discord-bot .
docker run -p 5000:5000 --env-file .env discord-bot
```

### Run Tests

```bash
python -m pytest tests/ -v
```

## Deployment

Pushes to `main` trigger a GitHub Actions workflow that:
1. Runs the test suite
2. Authenticates to Azure with GitHub OIDC
3. Builds and pushes a Docker image to Azure Container Registry
4. Updates the single-replica Azure Container App

The workflow requires these GitHub Actions secrets:

- `AZURE_CLIENT_ID`
- `AZURE_TENANT_ID`
- `AZURE_SUBSCRIPTION_ID`
- `ACR_NAME`
- `CONTAINERAPPS_NAME`
- `RESOURCE_GROUP`

A health check endpoint (`GET /health` on port 5000) reports bot connectivity and latency.

Runtime credentials are stored as Azure Container App secrets and are not managed by GitHub Actions.
