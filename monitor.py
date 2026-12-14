import time
import json
import os
import re
from datetime import date, datetime, time as clock_time, timedelta
from html import escape
from zoneinfo import ZoneInfo
from copy import deepcopy

import requests
from bs4 import BeautifulSoup

# CONSTANTS
URL = "https://haifa-stadium.co.il/%D7%9C%D7%95%D7%97_%D7%94%D7%9E%D7%A9%D7%97%D7%A7%D7%99%D7%9D_%D7%91%D7%90%D7%A6%D7%98%D7%93%D7%99%D7%95%D7%9F/"
STATE_FILE = "state.json"
MAX_HISTORY_ENTRIES = 100

ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")
HEBREW_WEEKDAYS = ("יום שני", "יום שלישי", "יום רביעי", "יום חמישי", "יום שישי", "יום שבת", "יום ראשון")

DATE_PATTERN = re.compile(
    r"\b(\d{2}/\d{2}/(?:\d{2}|\d{4}))\b"
)

TIME_PATTERN = re.compile(
    r"^\d{1,2}:\d{2}$"
)

class MonitorError(RuntimeError):
    """A monitor failure with a message safe to include in a status notification."""


# WEBSITE PARSING
def fetch_schedule_html():
    retry_delays = (0, 30, 90, 180, 300)
    for attempt, delay in enumerate(retry_delays, start=1):
        if delay:
            print(f"Retrying the stadium website in {delay} seconds...", flush=True)
            time.sleep(delay)

        print(f"Fetching stadium website (attempt {attempt}/{len(retry_delays)})...", flush=True)
        try:
            response = requests.get(
                URL,
                timeout=(20, 30),
                headers={"User-Agent": "Mozilla/5.0 (compatible; HaifaStadiumMonitor/1.0)"},
            )
            response.raise_for_status()
            return response.text
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as error:
            if attempt == len(retry_delays):
                raise MonitorError(
                    f"Could not connect to the stadium website after {attempt} attempts."
                ) from error
            print(f"Stadium website request failed: {type(error).__name__}.", flush=True)
        except requests.exceptions.HTTPError as error:
            raise MonitorError(f"The stadium website returned HTTP {error.response.status_code}.") from error


def parse_date(date_text):
    match = DATE_PATTERN.search(date_text)

    if not match:
        return None

    date_string = match.group(1)

    if len(date_string.split("/")[-1]) == 2:
        date_object = datetime.strptime(date_string, "%d/%m/%y")
    else:
        date_object = datetime.strptime(date_string, "%d/%m/%Y")

    return {
        "iso": date_object.strftime("%Y-%m-%d"),
        "display": date_object.strftime("%d.%m.%Y"),
    }


def extract_games(html, today):
    soup = BeautifulSoup(html, "html.parser")
    schedule = soup.select_one("section.sos-mx")
    if schedule is None:
        raise MonitorError("Could not find the stadium schedule section.")

    games_by_id = {}
    for card in schedule.select("article.somt-card:not(.somt-status-finished)"):
        metadata = [field.get_text(strip=True) for field in card.select(".somt-meta-item")]
        dates = [value for value in metadata if DATE_PATTERN.search(value)]
        if len(dates) != 1:
            raise MonitorError("A stadium match card has a missing or ambiguous date.")

        parsed_date = parse_date(dates[0])
        if parsed_date["iso"] < today:
            continue

        home = card.select_one(".somt-home")
        away = card.select_one(".somt-away")
        competition = card.select_one(".somt-subtitle") or card.select_one(".somt-badge")
        if home is None or away is None or competition is None:
            raise MonitorError(f"Incomplete stadium fixture for {parsed_date['iso']}.")

        team1 = home.get_text(" ", strip=True)
        team2 = away.get_text(" ", strip=True)
        competition_name = competition.get_text(" ", strip=True)
        if not all((team1, team2, competition_name)) or normalize_text(team1) == normalize_text(team2):
            raise MonitorError(f"Invalid stadium fixture for {parsed_date['iso']}.")

        times = [value for value in metadata if TIME_PATTERN.fullmatch(value)]
        if len(times) > 1:
            raise MonitorError(f"Ambiguous kickoff time for {parsed_date['iso']}.")

        game = {
            "date": parsed_date["iso"],
            "display_date": parsed_date["display"],
            "time": datetime.strptime(times[0], "%H:%M").strftime("%H:%M") if times else None,
            "team1": team1,
            "team2": team2,
            "competition": competition_name,
        }

        # The stadium repeats the featured match in the full schedule.
        key = game_id(game)
        previous = games_by_id.get(key)
        if previous is not None and find_changes(previous, game):
            raise MonitorError(f"Conflicting copies of a stadium fixture for {parsed_date['iso']}.")
        games_by_id.setdefault(key, game)

    return list(games_by_id.values())


def classify_removals(previous_index, current_index, today, pending):
    future_ids = {
        key for key, game in previous_index.items() if game["date"] > today
    }
    missing = future_ids - current_index.keys()
    held = set()
    if len(missing) >= 2 and len(missing) * 2 >= len(future_ids):
        held = missing.difference(pending)
        if held:
            warning = (
                f"{len(missing)} of {len(future_ids)} future games are missing from the stadium website. "
                f"Awaiting a second valid check for {len(held)} newly missing "
                f"{'game' if len(held) == 1 else 'games'}."
            )
            print(warning)
            if os.environ.get("GITHUB_OUTPUT"):
                with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                    print(f"removal_warning={warning}", file=output)
            elif os.environ.get("TELEGRAM_ERROR_CHAT_ID"):
                send_private_alert(f"⚠️ {warning}")
    return missing - held, held


def normalize_text(text):
    return re.sub(r"\s+", " ", text.strip().lower())

def game_id(game):
    """
    Identifies a game independently of its time.
    If the stadium changes the kickoff time or date, it's still recognized it as the same game.
    """

    return (
        f"{normalize_text(game['team1'])}|"
        f"{normalize_text(game['team2'])}|"
        f"{normalize_text(game['competition'])}"
    )

def find_changes(old_game, new_game):
    changes = {}

    for field in ["date", "time"]:
        if old_game.get(field) != new_game.get(field):
            changes[field] = {
                "old": old_game.get(field),
                "new": new_game.get(field),
            }

    return changes


def load_state():
    if not os.path.exists(STATE_FILE):
        return None

    with open(STATE_FILE, "r", encoding="utf-8") as file:
        state = json.load(file)

    state.setdefault("games", [])
    state.setdefault("reminders_sent", [])
    state.setdefault("history", [])

    return state


def save_state(state):
    state["history"] = state.get("history", [])[-MAX_HISTORY_ENTRIES:]
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(
            state,
            file,
            ensure_ascii=False,
            indent=2,
        )


def add_history(state, event_type, **data):
    event = {
        "detected_at": datetime.now(
            ISRAEL_TZ
        ).isoformat(timespec="seconds"),
        "type": event_type,
        **data,
    }

    state.setdefault("history", []).append(event)



def send_telegram_message(message, *, chat_id=None):
    bot_token = os.environ["TELEGRAM_BOT_TOKEN"]
    if chat_id is None:
        if os.environ.get("GITHUB_EVENT_NAME") == "schedule" and not scheduled_window_open():
            # Stop before the caller records an unsent group alert as delivered.
            raise MonitorError("Scheduled window closed before Telegram delivery.")
        chat_id = os.environ["TELEGRAM_CHAT_ID"]

    api_url = (
        f"https://api.telegram.org/bot"
        f"{bot_token}/sendMessage"
    )

    try:
        response = requests.post(
            api_url,
            data={
                "chat_id": chat_id,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=20,
        )
    
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as error:
        raise MonitorError(f"Telegram send failed ({type(error).__name__}).") from None

    if payload.get("ok") is not True:
        raise MonitorError("Telegram did not accept the message.")

    return payload["result"]["message_id"]


def send_private_alert(message):
    chat_id = os.environ.get("TELEGRAM_ERROR_CHAT_ID", "").strip()
    if not re.fullmatch(r"[1-9][0-9]*", chat_id):
        raise RuntimeError("TELEGRAM_ERROR_CHAT_ID must be a private Telegram chat ID.")
    send_telegram_message(message, chat_id=chat_id)


def game_batches(games, formatter):
    # Keep complete fixtures and HTML tags together in each Telegram message.
    batch = []
    for game in games:
        if len(formatter(batch + [game])) > 4000:
            if not batch or len(formatter([game])) > 4000:
                raise MonitorError("A single fixture is too long for a Telegram message.")
            yield batch
            batch = []
        batch.append(game)
    if batch:
        yield batch


def format_new_games_message(games, *, snapshot=False):
    count = len(games)
    if snapshot:
        intro = "המשחקים הקרובים בסמי עופר לפי הלוח המעודכן:"
    elif count == 1:
        intro = "נוסף משחק חדש ללוח:"
    else:
        intro = f"נוספו {count} משחקים חדשים ללוח:"

    return format_game_list(games, "🟢 <b>עדכון לוח המשחקים</b>", intro)


def format_game_list(games, heading, intro, *, include_weekday=False):
    message = f"{heading}\n\n{intro}\n"

    for number, game in enumerate(games, start=1):
        time = game["time"] or "שעה טרם פורסמה"
        display_date = game["display_date"]
        if include_weekday:
            weekday = date.fromisoformat(game["date"]).weekday()
            display_date = f"{HEBREW_WEEKDAYS[weekday]}, {display_date}"

        message += (
            f"\n<b>{number}. "
            f"{escape(game['team1'])} נגד "
            f"{escape(game['team2'])}</b>\n"
            f"🏆 {escape(game['competition'])}\n"
            f"📅 {escape(display_date)}\n"
            f"🕗 {escape(time)}\n"
        )

    message += (
            "\n🔗 <a href=\""
            + URL
            + "\">לוח המשחקים באתר סמי עופר</a>"
    )

    return message


def format_changed_games_message(changed_games):
    message = "🟡 <b>שינוי בלוח המשחקים</b>\n"

    for number, item in enumerate(changed_games, start=1):
        old_game = item["old"]
        new_game = item["new"]
        changes = item["changes"]

        old_time = old_game["time"] or "שעה טרם פורסמה"
        new_time = new_game["time"] or "שעה טרם פורסמה"

        message += (
            f"\n<b>{number}. "
            f"{escape(new_game['team1'])} נגד "
            f"{escape(new_game['team2'])}</b>\n"
            f"🏆 {escape(new_game['competition'])}\n"
        )

        if "date" in changes:
            message += (
                f"📅 {escape(old_game['display_date'])} → "
                f"<b>{escape(new_game['display_date'])}</b>\n"
            )
        else:
            message += f"📅 {escape(new_game['display_date'])}\n"

        if "time" in changes:
            message += (
                f"🕗 {escape(old_time)} → "
                f"<b>{escape(new_time)}</b>\n"
            )
        else:
            message += f"🕗 {escape(new_time)}\n"

    return message


def format_removed_games_message(games):
    message = (
        "⚠️ <b>שינוי בלוח המשחקים</b>\n\n"
        "המשחקים הבאים אינם מופיעים עוד בלוח באתר:\n"
    )

    for number, game in enumerate(games, start=1):
        time = game["time"] or "שעה טרם פורסמה"

        message += (
            f"\n<b>{number}. "
            f"{escape(game['team1'])} נגד "
            f"{escape(game['team2'])}</b>\n"
            f"🏆 {escape(game['competition'])}\n"
            f"📅 {escape(game['display_date'])}\n"
            f"🕗 {escape(time)}\n"
        )

    message += (
        "\n<i>הסרה מהאתר אינה בהכרח מעידה "
        "על ביטול המשחק.</i>"
    )

    return message


def format_failure_message(error):
    error_text = str(error)

    if len(error_text) > 500:
        error_text = error_text[:500] + "..."

    return (
        "🚨 <b>עמכם הסליחה</b>\n\n"
        "עלתה שגיאה בניסיון קריאת לוח המשחקים.\n"
        "ייתכן שמבנה האתר השתנה או שהאתר אינו זמין כרגע.\n\n"
        "אנו בודקים כעת את מקור התקלה ופועלים לטפל בה בהקדם.\n\n"
        f"<code>{escape(error_text)}</code>"
    )


def format_today_reminder(game):
    date = escape(game["display_date"])
    team1 = escape(game["team1"])
    team2 = escape(game["team2"])

    if game["time"]:
        time = escape(game["time"])
    else:
        time = "שעה טרם פורסמה"

    return (
        "🔴 <b>תזכורת למשחק היום</b>\n\n"
        f"<b>{team1} נגד {team2}</b>\n\n"
        f"🏆 {escape(game['competition'])}\n"
        f"📅 {date}\n"
        f"🕗 {time}\n"
        "📍 אצטדיון סמי עופר\n\n"
        "מומלץ להיערך לעומסי תנועה באזור."
    )


def send_weekly_roundup(state, games, local_date):
    days_since_sunday = (local_date.weekday() + 1) % 7
    week_start = local_date - timedelta(days=days_since_sunday)
    week_key = week_start.isoformat()
    if state.get("weekly_roundup_checked_for") == week_key:
        return

    week_end = (week_start + timedelta(days=6)).isoformat()
    pending = set(state.get("pending_removals", []))
    if any(game_id(game) in pending and game["date"] <= week_end for game in state["games"]):
        print("Deferring this week's roundup until missing games are checked again.")
        return

    weekly_games = sorted(
        (game for game in games if local_date.isoformat() <= game["date"] <= week_end),
        key=lambda game: (game["date"], game["time"] or "99:99", game_id(game)),
    )
    if weekly_games:
        send_telegram_message(
            format_game_list(
                weekly_games,
                "📆 <b>משחקי השבוע בסמי עופר</b>",
                "עד סוף השבוע הקרוב נותרו המשחקים הבאים:",
                include_weekday=True,
            )
        )
        print(f"Sent weekly roundup for {len(weekly_games)} game(s).")
    else:
        print("No remaining games this week.")

    state["weekly_roundup_checked_for"] = week_key
    save_state(state)


def reminder_deadline(game, local_date):
    afternoon = datetime.combine(local_date, clock_time(15), ISRAEL_TZ)
    if not game["time"]:
        return afternoon

    kickoff_time = clock_time.fromisoformat(game["time"].zfill(5))
    kickoff = datetime.combine(local_date, kickoff_time, ISRAEL_TZ)
    return min(afternoon, kickoff - timedelta(hours=1))


def scheduled_window_open():
    return 6 <= datetime.now(ISRAEL_TZ).hour < 15


def main():
    scheduled = os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    if scheduled and not scheduled_window_open():
        print("Outside scheduled hours. Skipping check.")
        return

    state = load_state()
    if (
        state is not None
        and state.get("announce_reset_schedule")
        and os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    ):
        print("Schedule reset pending. Start a fresh manual workflow run to publish the schedule.")
        return

    html = fetch_schedule_html()
    if scheduled and not scheduled_window_open():
        print("Window closed during fetch. Leaving state unchanged.")
        return

    local_date = datetime.now(ISRAEL_TZ).date()
    today = local_date.isoformat()
    current_games = extract_games(html, today)

    print(f"Found {len(current_games)} games.")

    if not current_games:
        raise MonitorError(
            "No games were detected. "
            "The website structure may have changed."
        )

    # A deliberate reset sends one current schedule, not a batch of additions.
    if state is not None and state.get("announce_reset_schedule"):
        if any(state[key] for key in ("games", "reminders_sent", "history")):
            raise MonitorError("The schedule reset requires completely empty game state.")

        current_games.sort(key=lambda game: (game["date"], game["time"] or ""))
        announcement = format_new_games_message(current_games, snapshot=True)
        if len(announcement) > 4000:
            raise MonitorError("The reset schedule is too long for one Telegram update.")
        send_telegram_message(announcement)
        state.pop("announce_reset_schedule")
        state["games"] = current_games
        add_history(state, "reset_schedule_announced", games_detected=len(current_games))
        save_state(state)
        print(f"Sent current schedule for {len(current_games)} game(s) after reset.")
        return

    # First run without a requested reset: establish a silent baseline.
    if state is None:
        state = {
            "games": current_games,
            "reminders_sent": [],
            "history": [],
        }

        add_history(
            state,
            "baseline_created",
            games_detected=len(current_games),
        )

        save_state(state)

        print(
            f"Initial baseline saved with "
            f"{len(current_games)} games."
        )

    else:
        previous_games = state.get("games", [])

        previous_index = {
            game_id(game): game
            for game in previous_games
        }

        current_index = {
            game_id(game): game
            for game in current_games
        }

        removed_ids, held_ids = classify_removals(
            previous_index, current_index, today, state.get("pending_removals", [])
        )

        previous_ids = set(previous_index)
        current_ids = set(current_index)

        # ----- New games -----

        new_ids = current_ids - previous_ids

        new_games = [
            current_index[game_key]
            for game_key in new_ids
        ]

        new_games.sort(
            key=lambda game: game["date"]
        )

        if new_games:
            for batch in game_batches(new_games, format_new_games_message):
                send_telegram_message(format_new_games_message(batch))
                for game in batch:
                    add_history(state, "game_added", game=deepcopy(game))
                state["games"].extend(batch)
                save_state(state)

            print(
                f"Sent new-game notification for "
                f"{len(new_games)} game(s)."
            )

        else:
            print("No new games detected.")

        # ----- Changed games -----

        changed_games = []

        for game_key in current_ids & previous_ids:
            old_game = previous_index[game_key]
            new_game = current_index[game_key]

            changes = find_changes(
                old_game,
                new_game,
            )

            if changes:
                changed_games.append(
                    {
                        "old": old_game,
                        "new": new_game,
                        "changes": changes,
                    }
                )

        changed_games.sort(
            key=lambda item: item["new"]["date"]
        )

        if changed_games:
            send_telegram_message(
                format_changed_games_message(
                    changed_games
                )
            )

            for item in changed_games:
                add_history(
                    state,
                    "game_changed",
                    before=deepcopy(item["old"]),
                    after=deepcopy(item["new"]),
                    changes=deepcopy(
                        item["changes"]
                    ),
                )

            print(
                f"Detected {len(changed_games)} "
                f"changed game(s)."
            )

        else:
            print("No game changes detected.")

        # ----- Removed games -----

        removed_games = [
            previous_index[game_key]
            for game_key in removed_ids
        ]

        removed_games.sort(
            key=lambda game: game["date"]
        )

        if removed_games:
            for batch in game_batches(removed_games, format_removed_games_message):
                send_telegram_message(format_removed_games_message(batch))
                for game in batch:
                    add_history(state, "game_removed", game=deepcopy(game))
                sent_ids = {game_id(game) for game in batch}
                state["games"] = [game for game in state["games"] if game_id(game) not in sent_ids]
                save_state(state)

            print(
                f"Detected {len(removed_games)} "
                f"removed future game(s)."
            )

        else:
            print("No confirmed future removals.")

        # Retain unconfirmed games so a reappearance is not announced as a new game.
        state["games"] = current_games + [previous_index[key] for key in sorted(held_ids)]
        if held_ids:
            state["pending_removals"] = sorted(held_ids)
        else:
            state.pop("pending_removals", None)

        save_state(state)

    # ----- Today's reminder -----

    reminders_sent = set(
        state.get("reminders_sent", [])
    )

    todays_games = [
        game
        for game in current_games
        if game["date"] == today
    ]

    for game in todays_games:
        reminder_id = game_id(game)

        if reminder_id in reminders_sent:
            print(
                f"Reminder already sent for "
                f"{game['team1']} vs "
                f"{game['team2']}."
            )
            continue

        if (
            os.environ.get("GITHUB_EVENT_NAME") == "schedule"
            and (not scheduled_window_open() or datetime.now(ISRAEL_TZ) > reminder_deadline(game, local_date))
        ):
            print(f"Reminder deadline passed for {game['team1']} vs {game['team2']}.")
            continue

        message_id = send_telegram_message(format_today_reminder(game))

        reminders_sent.add(reminder_id)

        state["reminders_sent"] = list(
            reminders_sent
        )

        add_history(
            state,
            "game_day_reminder_sent",
            game=deepcopy(game),
            telegram_message_id=message_id,
        )

        save_state(state)

        print(
            f"Sent today's reminder for "
            f"{game['team1']} vs "
            f"{game['team2']}."
        )

    if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        send_weekly_roundup(state, current_games, local_date)


if __name__ == "__main__":
    try:
        main()

    except Exception as error:
        print(f"Monitor failed: {error}")
        if os.environ.get("GITHUB_ACTIONS") == "true":
            output_path = os.environ.get("GITHUB_OUTPUT")
            if output_path:
                reason = str(error) if isinstance(error, MonitorError) else f"Monitor error ({type(error).__name__})."
                reason = " ".join(reason.split())[:500]
                with open(output_path, "a", encoding="utf-8") as output:
                    print(f"failure_reason={reason}", file=output)
            raise

        try:
            send_private_alert(format_failure_message(error))
        except Exception as telegram_error:
            print(
                "Could not send Telegram failure alert: "
                f"{telegram_error}"
            )

        raise
