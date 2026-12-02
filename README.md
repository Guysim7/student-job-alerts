# student-job-alerts

Watches tech companies' career sites for **student / intern / new-grad roles in Israel**
and sends each new posting to Telegram.

Runs every 20 minutes on GitHub Actions (GitHub's servers — no PC needed).

## Companies

| Company | Source |
|---|---|
| Amazon | amazon.jobs search API |
| Microsoft, NVIDIA | Eightfold careers API (jobs.nvidia.com) |
| Apple | jobs.apple.com (server-rendered data) |
| Google | Google Careers (server-rendered data) |
| Meta | metacareers.com (Playwright) |
| Palo Alto Networks (incl. CyberArk) | Workday API |
| monday.com | Ashby API |

Filtering (Israel only) happens in two stages — see the keyword lists at the top of `scraper.py`:

1. **Title:** a student role (`student`, `intern`, `graduate`, …) and not PhD/MSc in the title.
2. **Description:** the full job description is fetched (once per job, then cached) and the job is
   skipped if the requirements mention only M.Sc/PhD, or if nothing in it is CS-related
   (field of study such as computer science / software / EE / math, or programming skills).
   The degree level found is shown in the alert (🎓).

## Telegram bot commands

Send these to the bot; they're answered on the next run (within ~20 minutes).

- `/list` — all currently open matching roles, grouped by company
- `/stats` — count of open roles per company
- `/unmute` / `/mute` — turn the silent "✅ ran successfully" ping (sent every run) on / off. Off by default.

You also get a silent weekly digest on Sunday mornings.

## Self-monitoring

- If a scraper fails for ~6 hours straight (18 runs) (site changed, API moved), the bot sends one ⚠️ warning,
  and a ✅ note when it recovers.
- If the saved state is lost (e.g. the Actions cache expired), the next run marks all
  current openings as seen and sends a single "back online" summary instead of flooding you.
- The workflow re-enables itself on every scheduled run, so GitHub's 60-day inactivity rule
  doesn't switch it off.

## Setup

1. Create a bot with [@BotFather](https://t.me/BotFather) and get its token.
2. Get your chat ID (message the bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates`).
3. In the repo: **Settings → Secrets and variables → Actions** → add `TELEGRAM_TOKEN` and `TELEGRAM_CHAT_ID`.
4. **Actions** tab → *Student Job Alerts* → make sure it's enabled → *Run workflow* to test.

Run locally: `pip install -r requirements.txt && playwright install chromium && python scraper.py`
(put the two variables in a `.env` file).

