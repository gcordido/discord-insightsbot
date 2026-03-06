# Copilot Instructions — Discord Insights Bot

## On Session Start

Read the progress document to understand project state:

```
.copilot/PROGRESS.md
```

This file tracks:
- Completed and pending tasks
- GitHub issue links (#1-#16)
- Architecture decisions
- Next immediate action

## Build & Run

```bash
# Install dependencies (Python 3.13, use a venv)
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Run the bot locally
python3 src/main.py

# Run all tests
python -m pytest tests/ -v

# Run a single test class or method
python -m pytest tests/test_helpers.py::TestParseDateRange -v
python -m pytest tests/test_helpers.py::TestParseDateRange::test_valid_range -v

# Docker
docker build -t discord-bot . && docker run -p 5000:5000 --env-file .env discord-bot
```

No linter is configured. Copy `.env.sample` to `.env` and fill in values before running locally.

## Architecture

This is a Discord bot that extracts community feedback from a Microsoft AI Foundry Discord server, generates AI-powered summaries and sentiment reports, and uploads outputs to Azure Blob Storage.

**Core flow:** Discord slash command → fetch channel messages → call Azure OpenAI for analysis → upload result to Azure Blob Storage → return as Discord file attachment.

- **`src/main.py`** — Bot entrypoint; defines all slash commands (`/getmessages`, `/summarize`, `/analyze`, `/sentiment`, `/new_report`, `/ux_report`), shared helpers, the `Client` class (with health server), and blob storage integration.
- **`src/connections.py`** — Azure OpenAI client factory and the `get_response()` wrapper (sync call wrapped in `asyncio.to_thread`). All AI calls go through this module.
- **`src/sentiment.py`** — Sentiment scoring: batched API calls with fallback to individual scoring on failure. Also contains `summarize_scores()` for aggregation.
- **`src/sys_messages/`** — System prompt text files loaded at module level (e.g., `sentiment_batch.txt`, `ux_filter.txt`). Add new prompts here as `.txt` files.

**Deployment:** Pushes to `main` trigger a GitHub Actions workflow that builds a Docker image, pushes to Azure Container Registry, and updates an Azure Container App.

## Key Conventions

- **All AI calls** use `get_response()` from `connections.py`, which wraps the synchronous Azure OpenAI SDK in `asyncio.to_thread`. Retry logic uses tenacity with exponential backoff (3 attempts, 4–60s) targeting 429 and 5xx errors.
- **Role filtering:** Messages from `Microsoft`, `Admin`, and `Moderators` roles are excluded before any analysis. The constant `FILTERED_ROLES` is defined in `sentiment.py` and imported by `main.py`.
- **System prompts** are plain `.txt` files in `src/sys_messages/`, read at module load time via `Path.read_text()`.
- **Output files** (JSON, Markdown reports) go through `write_output()` which uploads to Azure Blob Storage and returns a `discord.File` from `BytesIO`. Never write generated files to disk.
- **All commands** are restricted to the `#insights` channel and require the Manage Messages permission, enforced by `check_permissions()`.
- **Logging** uses structured JSON format across all modules: `{"time":"...","level":"...","module":"...","message":"..."}`.
- **Date ranges** use `MM-DD-YYYY to MM-DD-YYYY` format. Defaults to a 60-day window ending now if not specified.
- **Batch processing** pattern: process items in batches of 25 (`BATCH_SIZE` / `FILTER_BATCH_SIZE`), with graceful fallback on batch failure.
- **Environment variables:** `DISCORD_GUILD` (not DISCORD_CHANNEL) for the server ID. Azure OpenAI uses `AZURE_OPENAI_API_BASE` (not `_ENDPOINT`). See `.env.sample` for the full list.
- **Tests** use pytest with `unittest.mock`. Async tests use `@pytest.mark.asyncio`. Tests import from `src/` via `sys.path` manipulation at the top of test files.
