"""Copy regressions exercised against the real launch corpus."""
import copy
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import cards as C
from update_launch import process_launch_data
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

class MissionBriefTests(unittest.TestCase):
    @staticmethod
    def launch(name):
        return copy.deepcopy(next(row['launch'] for row in ROWS if row['launch']['name'].endswith(name)))

    def slots(self, launch, mode='PRE_LAUNCH', hours=26, lg=False):
        return C.build_slots(launch, mode, launch['mission']['description'], '',
                             'A generic fact.', hours_until=hours, lg=lg)

    def test_crew_brief_holds_lead_while_supporting_card_rotates(self):
        launch = self.launch('Crew-13')
        for lg in (False, True):
            outputs = [self.slots(launch, hours=hours, lg=lg) for hours in (2, 14, 20, 26, 32, 48)]
            self.assertTrue(all(s[0]['label'] == 'MISSION BRIEF' for s in outputs))
            self.assertEqual(len({s[0]['text'] for s in outputs}), 1)
            if lg:  # Crew holds B. The X can rotate the third slot.
                self.assertGreater(len({s[2]['label'] for s in outputs}), 1)

    def test_routine_count_falls_back_but_starship_test_flight_leads(self):
        routine = self.launch('Starlink Group 15-27')
        self.assertNotEqual(self.slots(routine, hours=2)[0]['label'], 'MISSION BRIEF')
        test = self.launch('Starlink Group 31-1 (Starship Flight 14)')
        card = self.slots(test, lg=True)[0]
        self.assertEqual(card['label'], 'MISSION BRIEF')
        self.assertIn('first Starship flight to deploy satellites', card['text'])

    def test_strip_placeholder_without_losing_payload_details(self):
        for name, detail in [('Long March 6C | 7 satellites', 'BY70-4'),
                             ('Kinetica 1 | 9 satellites', 'technology demonstration')]:
            launch = self.launch(name)
            card = self.slots(launch, mode='POST_LAUNCH', hours=2)[0]
            self.assertEqual(card['label'], 'MISSION RECAP')
            self.assertIn(detail, card['text'])
            self.assertNotIn('details tbd', card['text'].lower())
        unknown = self.launch('Long March 6A | Unknown Payload')
        self.assertNotEqual(self.slots(unknown, hours=2)[0]['label'], 'MISSION BRIEF')

    def test_copied_context_does_not_discard_distinct_sentence(self):
        launch = self.launch('Crew-13')
        original = launch['mission']['description']
        context = launch['program'][0]['description']
        sentence = context.split('. ', 1)[0].rstrip('.') + '.'
        launch['mission']['description'] = f'{sentence} {original}'
        card = self.slots(launch, hours=2)[0]
        self.assertEqual(card['label'], 'MISSION BRIEF')
        self.assertEqual(card['text'], original)

    def test_short_payload_detail_survives_the_generator(self):
        launch = self.launch('Long March 6C | 7 satellites')
        # Reduce the real description to its named payload and purpose.
        launch['mission']['description'] = 'BY70-4 radio satellite.'
        output = process_launch_data(launch, 'POST_LAUNCH')
        self.assertEqual(output['lg_slot_a_label'], 'MISSION RECAP')
        self.assertEqual(output['lg_slot_a_text'], 'BY70-4 radio satellite.')

    def test_failure_leads_even_with_a_useful_brief(self):
        launch = self.launch('ChinaSat 4B')
        self.assertEqual(self.slots(launch, mode='POST_LAUNCH', lg=True)[0]['label'], 'LAUNCH FAILURE')

if __name__ == '__main__':
    unittest.main()
