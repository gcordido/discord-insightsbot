---
name: progress-tracker
description: Manages project progress tracking between PROGRESS.md files and GitHub Issues. Use when users want to (1) create a progress document for a project, (2) update task status as work completes, (3) convert pending tasks to GitHub issues, (4) sync progress with GitHub issues, (5) check what the next task is, or (6) add new tasks to track.
---

# Progress Tracker

Manage project progress documentation and synchronize with GitHub Issues.

## Quick Start

Create a progress document:
```bash
# Analyze codebase, then create PROGRESS.md at:
# .github/session/[project-name]/PROGRESS.md
```

Convert tasks to issues:
```bash
gh label create "phase:NAME" --color "COLOR"
gh label create "priority:high" --color "B60205"
gh issue create --title "TASK" --body "BODY" --label "phase:X" --label "priority:Y"
```

## Progress Document Structure

```markdown
# [Project Name] - Progress Document

> **Last Updated:** [ISO timestamp]
> **Project Location:** [path]
> **GitHub Repo:** [URL]
> **Issues:** [count] open

## Project Overview
[Brief description]
**Tech Stack:** [technologies]

## Architecture Change Log
| Date | Change | Reason |

## Completed Tasks ✅
### Phase N: [Name]
| Task | Status | Date | Notes |

## Pending Tasks 🔲
### Phase N: [Name]
| Task | Priority | Blocked By | Issue | Notes |

## Files Created
[tree]

## Key Decisions Made
[list]

## Known Issues / Considerations
[list]

## Quick Commands
[commands]

## Next Immediate Action
[next step]
```

## Workflows

### Create Progress Document

1. Analyze codebase structure and tech stack
2. Identify completed work (existing files, tests passing)
3. Identify pending work (TODOs, missing features)
4. Group tasks into logical phases
5. Write PROGRESS.md with all sections
6. Save to `.github/session/[project-name]/PROGRESS.md`

### Update Task Status

1. Move task from "Pending" to "Completed"
2. Add completion date
3. Update timestamp
4. Update "Next Immediate Action"
5. If GitHub issue exists, close it: `gh issue close N`

### Convert Tasks to Issues

Create labels first:
```bash
gh label create "phase:azure-deployment" --color "0052CC"
gh label create "phase:testing" --color "D93F0B"
gh label create "priority:high" --color "B60205"
gh label create "priority:medium" --color "FBCA04"
gh label create "priority:low" --color "C2E0C6"
```

For each pending task:
```bash
gh issue create \
  --title "Task title" \
  --body "## Task
[description]

## Acceptance Criteria
- [ ] [criteria]

## Notes
- Blocked by: [blockers]
- Blocks: [dependents]" \
  --label "phase:X" --label "priority:Y"
```

Update PROGRESS.md with issue links in new "Issue" column.

### Linking Commits/PRs to Issues

Use GitHub keywords in commit messages or PR descriptions to auto-close issues when merged:

| Keyword | Effect |
|---------|--------|
| `Fixes #N` | Closes issue #N when merged |
| `Closes #N` | Closes issue #N when merged |
| `Resolves #N` | Closes issue #N when merged |

**Commit example:**
```bash
git commit -m "Initialize azd with dev environment

Fixes #1"
```

**PR description example:**
```markdown
## Summary
Set up Azure Developer CLI configuration for the project.

Closes #1, #2
```

**Multiple issues:** Use comma-separated references: `Fixes #1, #2, #3`

**Best practice:** Always reference the issue being addressed in commits that complete work, so the issue automatically closes when the code is merged.

### Sync with GitHub

1. Fetch closed issues: `gh issue list --state closed`
2. Move corresponding tasks to Completed
3. Fetch open issues: `gh issue list --state open`
4. Add any new issues to Pending
5. Update timestamp

## Integration Rules

**On session start:**
1. Read PROGRESS.md if exists to understand project state.
2. Fetch all open GitHub issues: `gh issue list --state open --json number,title,labels,assignees`
3. Compare open issues against Pending Tasks in PROGRESS.md.
4. Any open issues not already tracked in PROGRESS.md must be added to the appropriate phase in Pending Tasks — these may have been created by collaborators between sessions.
5. Update the issue count in the metadata header.

**After completing work:** Update PROGRESS.md, commit changes with `Fixes #N` to auto-close related issues.

**When adding tasks:** Add to appropriate phase, optionally create issue, set priority and blockers.

## Label Colors

| Label | Color | Use |
|-------|-------|-----|
| `priority:high` | #B60205 | Blocking work |
| `priority:medium` | #FBCA04 | Normal priority |
| `priority:low` | #C2E0C6 | Nice to have |
| `phase:*` | Varies | Group by phase |
