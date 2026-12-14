import os
import unittest
from datetime import datetime
from unittest.mock import patch

import monitor


@patch.dict(os.environ, GITHUB_EVENT_NAME="schedule")
class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(monitor, "datetime", wraps=datetime))
        self.fetch = self.enterContext(patch.object(monitor, "fetch_schedule_html"))
        self.send = self.enterContext(patch.object(monitor, "send_telegram_message"))
        self.saved = self.enterContext(patch.object(monitor, "save_state"))
        self.enterContext(patch.object(monitor, "send_weekly_roundup"))
        game = dict(date="2026-12-14", display_date="14.12.2026", time="20:00",
                    team1="A", team2="B", competition="League")
        self.state = dict(games=[game], reminders_sent=[], history=[])
        self.enterContext(patch.object(monitor, "load_state", return_value=self.state))
        self.enterContext(patch.object(monitor, "extract_games", return_value=[game]))

    def at(self, hour, minute=0):
        self.clock.now.return_value = datetime(2026, 12, 14, hour, minute, tzinfo=monitor.ISRAEL_TZ)

    def test_off_hours_skip_without_consuming_reminder(self):
        for hour, minute in [(2, 5), (4, 12), (5, 59), (15, 0), (20, 49)]:
            self.at(hour, minute)
            monitor.main()
        self.fetch.assert_not_called()
        self.saved.assert_not_called()
        self.send.assert_not_called()
        self.at(6)
        monitor.main()
        self.at(8, 13)
        monitor.main()
        self.send.assert_called_once()

    def test_retry_crossing_cutoff(self):
        self.at(14, 59)
        self.fetch.side_effect = lambda: self.at(15)
        monitor.main()
        self.saved.assert_not_called()
        self.send.assert_not_called()

    def test_early_kickoff(self):
        self.state["games"][0]["time"] = "15:00"
        self.at(14, 1)
        monitor.main()
        self.send.assert_not_called()

    def test_manual_override(self):
        os.environ["GITHUB_EVENT_NAME"] = "workflow_dispatch"
        self.at(16)
        monitor.main()
        self.send.assert_called_once()
