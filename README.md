# student-job-alerts

Watches tech companies' career sites for **student / intern / new-grad roles in Israel**
and sends each new posting to Telegram.

Runs hourly on GitHub Actions (GitHub's servers — no PC needed).

## Companies

| Company | Source |
|---|---|
| Amazon | amazon.jobs search API |
| Microsoft | careers search API |
| Apple | jobs.apple.com (server-rendered data) |
| Google | Google Careers (server-rendered data) |
| Meta | metacareers.com (Playwright) |
| NVIDIA, Intel, Motorola Solutions | Workday API |
| Palo Alto Networks (incl. CyberArk) | Workday API |
| Mobileye | Lever (EU) API |
| monday.com | Ashby API |

Jobs are kept only if the title looks like a student role, is CS-relevant, isn't PhD/MSc-only,
and is located in Israel. See the keyword lists at the top of `scraper.py`.

## Telegram bot commands

Send these to the bot; they're answered on the next hourly run.

- `/list` — all currently open matching roles, grouped by company
- `/stats` — count of open roles per company
- `/mute` / `/unmute` — turn the silent "✅ ran successfully" ping off / on

You also get a silent weekly digest on Sunday mornings.

## Self-monitoring

- If a scraper fails 6 runs in a row (site changed, API moved), the bot sends one ⚠️ warning,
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
