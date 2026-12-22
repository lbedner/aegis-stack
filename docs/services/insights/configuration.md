# Configuration

All Insights configuration is done through environment variables in your `.env` file.

## GitHub Configuration

```bash
# Required for GitHub Traffic and Stars collectors
INSIGHT_GITHUB_TOKEN=ghp_your_personal_access_token
INSIGHT_GITHUB_OWNER=your-username
INSIGHT_GITHUB_REPO=your-repo
```

### Token requirements

The GitHub token needs `repo` scope for traffic data access. Stars data requires the `read:user` scope for profile fetching.

## PyPI Configuration

```bash
# Required for PyPI collector
INSIGHT_PYPI_PACKAGE=your-package-name
```

No API key needed - PyPI data is queried from the public ClickHouse endpoint.

## Plausible Configuration

```bash
# Required for Plausible collector
INSIGHT_PLAUSIBLE_API_KEY=your_plausible_api_key
INSIGHT_PLAUSIBLE_SITES=your-site.com
```

### Multiple sites

Comma-separate multiple site IDs:

```bash
INSIGHT_PLAUSIBLE_SITES=docs.example.com,blog.example.com
```

### API key

Generate at Plausible dashboard > Settings > API Keys. Requires read access.

## Reddit Configuration

No configuration needed. Reddit posts are tracked on-demand via the CLI:

```bash
my-app insights reddit add https://reddit.com/r/subreddit/comments/id/title
```

## Collection Intervals

The scheduler runs each source's collection (`app/services/insights/scheduled_jobs.py`).

| Source | Runs | Notes |
|--------|------|-------|
| GitHub Traffic | Daily, 12:00 | Must run within 14 days or data is lost |
| GitHub Stars | Daily, 12:00 | Only new stars are read |
| GitHub Events | Daily, 12:00 | ClickHouse data updates daily |
| PyPI | Daily, 18:00 | ClickHouse has ~2 day lag |
| Plausible | Hourly | |
| Reddit | On-demand | Manual via CLI |

When GitHub's rate limit is spent, a run waits up to a minute for it and is otherwise put off: what it already wrote is kept, and the next run reads the rest.

### Staleness detection

Sources are considered stale after 3x their collection interval. A stale source triggers a warning badge on the Insights card in Overseer.

## Scheduler Setup

For automated collection, include the scheduler component. The collector jobs are listed in the service's own `app/services/insights/scheduled_jobs.py`, run on the worker when the project has one, and are re-applied from code on every scheduler restart, so a normal redeploy is enough to pick them up.

## Database

Insights requires the database component. All data is stored in SQLite (default) or PostgreSQL.

### Tables created

| Table | Purpose |
|-------|---------|
| `insight_source` | Source registry (GitHub, PyPI, etc.) |
| `insight_metric_type` | Metric type definitions |
| `insight_metric` | Time-series data with JSONB metadata |
| `insight_record` | All-time records (reserved for future use) |
| `insight_event` | Timeline events (releases, stars, milestones) |

Tables are created automatically via the database init hook. Seed data (sources + metric types) is populated on first startup.
