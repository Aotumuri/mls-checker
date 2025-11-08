# Crowdin Activity Reporter

This repository contains a small Python utility that connects to the Crowdin API and prints an activity snapshot for a project. The report highlights active contributors, per-language progress, languages that have gone quiet, the top translator per locale (via the Top Members report), and contributors whose approval ratio exceeds 40%.

## Setup

1. Copy `.env.example` to `.env` and fill in your Crowdin project details:

   ```bash
   cp .env.example .env
   ```

   Required keys:

   - `CROWDIN_API_TOKEN` – a personal access token with *Project > View* permissions (and *Reports* if you want richer data).
   - `CROWDIN_PROJECT_ID` – the numeric ID of the project you want to inspect.

   Optional keys:

   - `CROWDIN_BASE_URL` – override the API base URL (useful for custom environments).
   - `CROWDIN_ORGANIZATION_DOMAIN` – enterprise domain (`your-org` in `https://your-org.crowdin.com`). Only set this when using Crowdin Enterprise.
   - `CROWDIN_ACTIVE_DAYS` – window (in days) to decide who is "active" (defaults to 30).
   - `CROWDIN_TOP_CONTRIBUTORS` – how many top contributors to list per language (defaults to 5).

2. Install dependencies with [uv](https://github.com/astral-sh/uv):

   ```bash
   uv sync
   ```

   This creates an isolated environment with all required packages (`httpx` and `python-dotenv`).

## Usage

Run the reporter from the repository root using uv:

```bash
uv run python crowdin_report.py
```

Useful flags:

- `--days 14` – change the activity window.
- `--top 3` – show only the top 3 contributors per language.
- `--json` – output the aggregated data as JSON instead of a human-readable summary.
- `--project 123456` – override the project ID without editing `.env`.

You can also invoke the module directly:

```bash
uv run -m crowdin_report -- --json
```

Example output:

```
Project: Sample App (ID: 123456) | Source language: en | Targets: 12
Last project activity: 2024-03-01T12:30:00Z

Languages by activity:
  - Japanese [ja]: 85.0% translated, 80.0% approved, 12500 words by contributors
      · alice: 8200 words translated, 6000 words approved
      · bob: 4300 words translated, 3600 words approved
  - French [fr]: 40.0% translated, 35.0% approved, 5400 words by contributors
      · charles: 5400 words translated, 4000 words approved
  - German [de]: 0.0% translated, 0.0% approved, 0 words by contributors (inactive)

Active contributors (last 30 days):
  - alice: 8200 words | Last activity: 2024-05-01T09:42:11+00:00 | ja (8200 words)
  - charles: 5400 words | Last activity: 2024-04-28T18:10:00+00:00 | fr (5400 words)

Inactive contributors:
  - bob: 4300 words total | Last activity: 2023-11-19T14:05:00+00:00

Inactive languages (no recorded translation progress):
  - de
```

> **Note:** The script uses only the Python standard library. Feel free to adapt the output or integrate the JSON data into your own dashboards.

## Troubleshooting

- **401 Unauthorized** – verify the token and ensure it has access to the project.
- **404 Not Found** – double-check the project ID and whether the token can access it.
- **SSL / network errors** – ensure your environment can reach `api.crowdin.com` (or your enterprise domain) and that outbound connections are allowed.
