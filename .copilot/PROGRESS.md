# Discord Insights Bot - Progress Document

> **Last Updated:** 2026-03-06T00:49:00Z
> **Project Location:** `/Users/gcordido/Local Documents/Projects/2025/discord-bot`
> **GitHub Repo:** https://github.com/gcordido/discord-insightsbot
> **Issues:** 3 open (#3, #8, #9)

## Project Overview

Discord bot that extracts community feedback from the Microsoft AI Foundry Discord server, generates AI-powered summaries and sentiment reports, and uploads outputs to Azure Blob Storage.

**Tech Stack:** Python 3.13, discord.py, Azure OpenAI, Azure Blob Storage, Docker, GitHub Actions

## Architecture

```
src/
├── main.py              # Bot entrypoint, all slash commands, shared helpers, Client class
├── connections.py        # Azure OpenAI client factory + get_response() wrapper
├── sentiment.py          # Sentiment scoring (batched + fallback) and summarize_scores()
└── sys_messages/         # System prompt .txt files loaded at module level
    ├── analyze.txt
    ├── new_report.txt    # JSON with key_takeaways, sentiment_summary, opportunities prompts
    ├── sentiment_batch.txt
    ├── sentiment_single.txt
    ├── summarize.txt
    ├── ux_filter.txt
    └── ux_report.txt     # JSON with design_themes, sentiment_summary, actionable_items, engagement_opportunities
tests/
└── test_helpers.py       # pytest tests for helpers, sentiment, and UX filter
.github/workflows/
└── build-and-deploy-containerapp.yml  # CI/CD: build Docker → push ACR → update Container App
```

## Architecture Change Log

| Date       | Change                                | Reason                                    |
|------------|---------------------------------------|-------------------------------------------|
| 2026-03-06 | Added `/ux_report` command (PR #7)    | UX/design feedback extraction capability  |
| 2026-02-xx | Azure Blob Storage integration (PR #6)| Replace local file storage with cloud      |
| 2026-02-xx | Prompt & reliability improvements     | Better AI responses, retry logic          |

## Slash Commands

| Command        | Scope          | Output  | Description                                          |
|----------------|----------------|---------|------------------------------------------------------|
| `/getmessages` | Single channel | JSON    | Raw message export                                   |
| `/summarize`   | Single channel | MD      | AI-generated theme summary (no sentiment scoring)    |
| `/analyze`     | Single channel | MD      | Sentiment scoring + AI analysis report               |
| `/sentiment`   | Single channel | JSON    | Raw sentiment-scored message export                  |
| `/new_report`  | Multi-channel  | MD      | Pulse report: Key Takeaways + Sentiment + Opportunities |
| `/ux_report`   | Multi-channel  | MD      | UX feedback: Design Themes + Sentiment + Actions + Engagement |

### Command Overlap Analysis

- `/getmessages` vs `/sentiment`: Both export JSON. `/getmessages` is raw; `/sentiment` adds scores. **Distinct purposes.**
- `/summarize` vs `/analyze`: Both produce single-channel MD. `/summarize` is theme-only; `/analyze` adds sentiment. **Potentially mergeable** but low priority.
- `/new_report` vs `/ux_report`: Both multi-channel. `/new_report` is general; `/ux_report` has UX pre-filter. **Distinct scopes** with shared infrastructure.

**Verdict:** No commands are fully redundant.

## Completed Tasks ✅

### Phase 1: Core Bot
| Task                          | Status | Date       | Notes                              |
|-------------------------------|--------|------------|------------------------------------|
| Sentiment analysis (batched)  | ✅     | —          | With fallback to individual scoring |
| Date range functionality      | ✅     | —          | MM-DD-YYYY to MM-DD-YYYY format    |
| Health check server           | ✅     | —          | For Azure Container App readiness  |
| Azure Blob Storage            | ✅     | PR #6      | Replaced local file storage        |
| Prompt & reliability          | ✅     | PR #6      | Tenacity retry, better prompts     |

### Phase 2: UX Report
| Task                          | Status | Date       | Notes                              |
|-------------------------------|--------|------------|------------------------------------|
| `/ux_report` command          | ✅     | 2026-03-06 | PR #7 merged to main               |
| `filter_design_messages()`    | ✅     | 2026-03-06 | AI-powered design feedback filter  |
| UX report tests (7 tests)    | ✅     | 2026-03-06 | Role filtering, batching, fencing  |
| Command overlap analysis      | ✅     | 2026-03-06 | No redundant commands found        |

### Phase 3: Report Improvements
| Task                                   | Status | Date       | Notes                                      |
|----------------------------------------|--------|------------|--------------------------------------------|
| Fix Microsoft roles in Key Takeaways   | ✅     | 2026-03-12 | PR #11 merged, fixes #8. Filtered `community_messages` before key_takeaways AI call |

## Pending Tasks 🔲

### Phase 3: Report Improvements (continued)
| Task                               | Priority | Blocked By | Issue | Notes                                      |
|------------------------------------|----------|------------|-------|--------------------------------------------|
| Group Key Takeaways by relevance   | Medium   | —          | [#9](https://github.com/gcordido/discord-insightsbot/issues/9) | Order by message volume, `/new_report` only |

### Phase 4: CI/CD
| Task                                    | Priority | Blocked By | Issue | Notes                                          |
|-----------------------------------------|----------|------------|-------|-------------------------------------------------|
| Verify & improve CI/CD pipeline         | Medium   | —          | [#10](https://github.com/gcordido/discord-insightsbot/issues/10)  | Add tests step, health check, rollback strategy |

## Key Decisions Made

- **Branching:** Always create `feature/<name>` or `fix/<name>` branches. Never commit directly to `main`.
- **Role filtering:** `FILTERED_ROLES = ('Microsoft', 'Admin', 'Moderators')` defined in `sentiment.py`, imported where needed.
- **AI calls:** All go through `get_response()` in `connections.py` with tenacity retry (3 attempts, exponential backoff).
- **Output pattern:** `write_output()` → Azure Blob upload → `discord.File` from `BytesIO`. Never write to disk.
- **System prompts:** Plain `.txt` files in `src/sys_messages/`, loaded at module level.

## Known Issues / Considerations

- `build_pulse_report()` and `build_ux_report()` share duplicated message collection loops — future refactor candidate
- **🔑 Azure Secrets / Tenant Migration:** When migrating Azure tenants, update these GitHub repo secrets: `AZURE_CREDENTIALS` (service principal JSON with `clientId`, `clientSecret`, `tenantId`, `subscriptionId`), `ACR_NAME`, `CONTAINERAPPS_NAME`, `RESOURCE_GROUP`. The workflow uses direct `az login --service-principal` because `azure/login` v1/v2 dropped `creds` support — consider migrating to OIDC federated credentials at that time to eliminate client secret rotation.

## Quick Commands

```bash
# Install & activate
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Run tests
python -m pytest tests/ -v

# Run bot locally
python3 src/main.py

# Docker
docker build -t discord-bot . && docker run -p 5000:5000 --env-file .env discord-bot
```

## Next Immediate Action

Group Key Takeaways by relevance ([Issue #9](https://github.com/gcordido/discord-insightsbot/issues/9)) — order by message volume in `/new_report`.
