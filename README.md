# hourly-logger (public GitHub Actions, paper only)

Minimal forward logger for the four Kalshi hourly temperature cities (NYC, Chicago, Miami, LA). It uses only public, unauthenticated endpoints. No secrets, no Kalshi or Synoptic account, no orders.

This folder is a ready-to-push **public** repo root. It has not been created on GitHub or pushed from this box.

## What it records

At T−30, T−10, T−5, T−2, T−1 and T+0 around each UTC hour it appends one JSONL row to `data/YYYY-MM-DD.jsonl` with:

- the public Weather Index (`v`, status, per-station readings) for `nyc`, `chicago`, `miami`, `la-coastal`
- the open `KXTEMPNYCHS` / `KXTEMPCHIHS` / `KXTEMPMIAH` / `KXTEMPLAXHS` yes bid/ask ladder

Index history on Kalshi is only a few days, so this has to run going forward. After about two weeks, test whether the last published minutes predict the settled index better than the book.

## How to publish (do this yourself)

1. Create a new **public** GitHub repository (Actions minutes on standard GitHub-hosted runners are free for public repos).
2. Push this folder as the repo root (`log_hourly.py` and `.github/workflows/hourly-index.yml` at the top level).
3. In the repo, enable Actions if prompted. The workflow has `workflow_dispatch`, so you can run a one-shot `once` job from the Actions tab to confirm a commit lands in `data/`.
4. Leave the repo public. Do not add secrets. Scheduled workflows on public repos are disabled after 60 days with no repository activity; the hourly commits themselves count as activity.

Local plumbing check (writes one row under `data/`):

```
python3 log_hourly.py --once
```

## Design (fair use)

GitHub’s official limits: the shortest cron interval is **5 minutes**, and the `schedule` event “can be delayed during periods of high loads,” including “the start of every hour,” when “some queued jobs may be dropped.” So this does **not** poll every minute and does **not** hold a runner all hour.

| job | cron (UTC) | what it does | typical runner time |
|---|---|---|---|
| T−30 | `22 * * * *` | wait until :30 if early, one snapshot, exit | ~1–2 min |
| settle | `50 * * * *` | snapshot T−10 if not missed, then wait for T−5, T−2, T−1, T+0 | ~11 min if on time |

About 5–6 hours of public-runner time per day, not 24. A 24/7 in-job loop, or a job per minute, would be the pattern to avoid.

## Trade-offs vs a real always-on host

- **T−2 / T−1 are best-effort.** If Actions starts the :50 job after :58, T−10 and T−5 are missed; the script still tries T−2, T−1 and T+0. If it starts after the hour, you get one `late` row. High load at :00 is exactly why the job starts at :50 and waits, rather than being scheduled at :58 or :00.
- **Not a per-minute index tape.** You only get the six slots above, not 60 samples an hour. A later Cloudflare Workers cron (email signup, no card, every minute, 10 ms CPU) or an always-on VM could fill that gap if the T−1 misses are too frequent.
- **Public data.** Quotes, index values, and this research log will be visible in the repo.
- **Storage grows.** Roughly a couple of MB per day of JSONL (~60–80 MB/month). Fine for git; compact later if needed.
- **Python 3 on `ubuntu-latest`, stdlib only.** No dependencies to pin or cache.

## Endpoints

```
GET https://api.elections.kalshi.com/trade-api/v2/live_data/weather/{nyc|chicago|miami|la-coastal}?last_sec=600&detailed=true
GET https://api.elections.kalshi.com/trade-api/v2/markets?series_ticker=KXTEMPNYCHS&status=open
```

LA’s index city slug is `la-coastal` (not `lax`). Series tickers stay `KXTEMP*LAXHS`.
