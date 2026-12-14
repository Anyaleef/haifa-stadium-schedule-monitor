# Haifa Stadium Alert Bot

![Status](https://img.shields.io/badge/status-active-brightgreen) ![Use](https://img.shields.io/badge/use-personal%20project-blue)

A personal Python bot that tracks the Sammy Ofer Stadium game schedule in Haifa and sends Telegram alerts in Hebrew.

> [!CAUTION]
> **Disclaimer:** This is an independent, unofficial community project and is not affiliated with or endorsed by Sammy Ofer Stadium.

## Why I built this

Game days at Haifa Stadium can cause significant traffic congestion and road delays in the surrounding area.
Instead of manually checking the stadium website, this project monitors the schedule automatically and sends useful updates through Telegram.

## Live alerts

Join the [Haifa Stadium Alerts community](https://t.me/+a9wMn-xBOO81YzBk) for schedule changes, game-day reminders, and weekly roundups.

The community is private, and join requests are reviewed before access is granted.

## Telegram notifications

### Community group

| Alert | When the bot sends it |
| --- | --- |
| 🟢 New games | A game appears on the published schedule. |
| 🟡 Schedule change | A game moves to a different date or its kickoff time changes, including when the stadium first publishes the time. |
| ⚠️ Game removed | A future game disappears from the schedule. Large removals require a second check. Removal alone does not confirm cancellation. |
| 🔴 Game-day reminder | A check finds a game scheduled for today and the bot has no record of sending its reminder. |
| 📆 Weekly roundup | The first scheduled check to reach the roundup each week lists games from that day through Saturday. If there are none, the bot skips the message. |

### Private messages to the maintainer

Routine scheduled successes stay silent. The maintainer receives private Telegram messages in these cases.

- 🟢 **Manual success** confirms a live check with the date and time in Israel.
- 🟢 **Recovery** marks the first successful live check after a failed check on the same branch. A manual recovery sends one message.
- ⚠️ **Possible mass removal** always adds a warning, even on an otherwise silent scheduled success. It reports how many games are missing and how many await confirmation.
- 🔴 **Failure** includes the date and time, the reason or failed step, and a link to the [workflow](https://github.com/Anyaleef/haifa-stadium-schedule-monitor/actions/workflows/daily-check.yml). When available, it also shows how long the failed step or job ran.

Recovery detection uses the latest live `check-page` result in recent GitHub Actions history. Notification tests do not count. If history is unavailable, the workflow logs a warning and may miss a recovery notice. Manual confirmations and removal warnings still go through.

If GitHub cannot supply the completion time, the message labels the time it was reported. If private delivery fails, GitHub Actions records the error. The group receives game notices only.

## Automation

GitHub Actions requests a run every two hours at minute 13 in Israel time. GitHub can delay starts, so a lightweight job checks the actual local time. Only runs arriving **from 06:00 until 15:00** can start an automatic stadium check. With no delays these checks run at 06:13, 08:13, 10:13, 12:13 and 14:13. Checks on the same branch run one at a time.

The monitor checks the time again before fetching, after retries and before sending group alerts. Outside the window it leaves pending alerts for a later check. If no check succeeds in time, a game-day reminder can be missed. Private diagnostics and manual runs are exempt.

Scheduled checks skip game-day reminders after **15:00 or one hour before kickoff**, whichever comes first. If kickoff is unknown, the cutoff is 15:00. For example, a 15:00 kickoff has a 14:00 reminder cutoff.

### Manual runs

Open [Daily Stadium Schedule Check](https://github.com/Anyaleef/haifa-stadium-schedule-monitor/actions/workflows/daily-check.yml), select **Run workflow**, and choose a mode.

| Mode | What happens |
| --- | --- |
| `check` | Runs a live check, can send group alerts, and saves schedule changes. Manual checks skip the weekly roundup and can send a pending reminder after the scheduled cutoff. |
| `test-success` | Simulates a successful check and sends a private 🟢 test message. |
| `test-failure` | Deliberately fails the `test-status` job and sends a private 🔴 test message. The overall run appears red by design. |

Both tests skip the stadium website and leave `state.json` untouched. Look for a green **notify-private** job to confirm Telegram accepted the `[TEST]` message.

## How it works

The workflow uses Python 3.12, Requests, BeautifulSoup, and the Telegram Bot API.

1. The monitor fetches the stadium schedule. For connection errors and timeouts, it makes up to **five attempts** per check, waiting 30, 90, 180, and 300 seconds between attempts. HTTP errors stop the check immediately.
2. It matches games by home team, away team, and competition. It compares the date and kickoff time against the saved schedule. If `state.json` is missing, the first check establishes a baseline without announcing every game as new.
3. The monitor records the schedule, reminder IDs, weekly roundup status, and up to 100 recent events in `state.json`. GitHub Actions commits changes back to the branch for the next check.

### Large schedule changes

The bot accepts any number of new games and splits long announcements into multiple Telegram messages.

If at least two future games disappear and they account for at least half of the previously listed future games, the bot warns the maintainer privately and saves their IDs in `pending_removals`. Other additions and changes still go to the group.

The next valid scheduled or manual check confirms each missing game separately. The group hears only about games that are still missing and still in the future. A returning game keeps its original identity. Failed fetches, empty or unreadable schedules, and notification tests leave pending removals untouched. If a pending game falls within the current week, the weekly roundup waits for a scheduled check after the uncertainty clears.

## Configuration

For GitHub Actions, add these repository secrets under **Settings → Secrets and variables → Actions**. For local runs, use environment variables with the same names.

| Name | Purpose |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | Authenticates the bot with Telegram. |
| `TELEGRAM_CHAT_ID` | Identifies the community group for game alerts. |
| `TELEGRAM_ERROR_CHAT_ID` | Identifies the maintainer's private chat for manual confirmations, failures, recoveries, warnings, and tests. |

Open a private chat with the bot and tap **Start** before enabling private alerts. Use the positive numeric chat ID. If the private ID is missing, normal workflow checks log a warning and skip the private message. Delivery tests fail until the ID is configured.

## Running locally

Running `python monitor.py` performs a live check and writes to the local `state.json`. It can send group messages, including reminders after the scheduled cutoff. Local runs can send private failure alerts and warnings about possible mass removals. Use a workflow test mode above to test private delivery in isolation.

Install the dependencies with Python 3.12.

```bash
pip install -r requirements.txt
```

#### Windows PowerShell

```powershell
$env:TELEGRAM_BOT_TOKEN="your_bot_token"
$env:TELEGRAM_CHAT_ID="your_group_chat_id"
$env:TELEGRAM_ERROR_CHAT_ID="your_private_chat_id"

python monitor.py
```

#### macOS / Linux

```bash
export TELEGRAM_BOT_TOKEN="your_bot_token"
export TELEGRAM_CHAT_ID="your_group_chat_id"
export TELEGRAM_ERROR_CHAT_ID="your_private_chat_id"

python monitor.py
```

## Project structure

```text
haifa-stadium-schedule-monitor/
│
├── monitor.py
├── requirements.txt
├── state.json
├── README.md
└── .github/
    └── workflows/
        └── daily-check.yml
```

## Limitations

The parser depends on the structure and wording of the official stadium website.
Significant changes to the site's HTML or schedule format may require an update to the parser.

A competition-name change is treated as a different game identity. In that case, the monitor may report the previous entry as removed and the updated entry as newly added.

## Third-party materials

Third-party names, trademarks, website content, and other third-party materials remain the property of their respective owners.
