"""Copy regressions exercised against the real launch corpus."""
import copy
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import cards as C
from test_cards import pad_year_for

ROWS = json.loads((Path(__file__).parent / 'fixtures/launches.json').read_text())

class CopyTests(unittest.TestCase):
    def test_plain_cadence(self):
        for row in ROWS:
            self.assertNotIn('Their year has run at', C.cadence_card(row['launch']) or '')

    def test_pad_hosts_launches(self):
        for row in ROWS:
            text = C.pad_card(row['launch'], pad_year_for(row['launch'])) or ''
            self.assertNotIn('has flown', text)
            self.assertNotIn('to reset', text)

    def test_window_duration(self):
        launch = copy.deepcopy(ROWS[3]['launch'])
        self.assertIn('Starship', launch['name'])
        launch['updates'] = []
        launch['status']['abbrev'] = 'TBC'
        self.assertIn('1 hour 15 minutes', C.outlook_card(launch, 'PRE_LAUNCH'))

    def test_one_minute_is_not_instantaneous(self):
        from datetime import datetime, timedelta
        launch = copy.deepcopy(ROWS[4]['launch'])
        launch['updates'] = []
        launch['status']['abbrev'] = 'TBC'
        start = datetime.fromisoformat(launch['window_start'].replace('Z', '+00:00'))
        launch['window_end'] = (start + timedelta(minutes=1)).isoformat()
        text = C.outlook_card(launch, 'PRE_LAUNCH')
        self.assertIn('lasts 1 minute', text)
        self.assertNotIn('instantaneous', text)

    def test_instantaneous_opportunity(self):
        launch = copy.deepcopy(ROWS[4]['launch'])
        launch['updates'] = []
        launch['status']['abbrev'] = 'TBC'
        text = C.outlook_card(launch, 'PRE_LAUNCH')
        self.assertNotIn('or not at all', text)
        self.assertIn('another opportunity', text)

if __name__ == '__main__':
    unittest.main()
