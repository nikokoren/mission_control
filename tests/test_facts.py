"""Persistent coverage checks using the real fact bank and launch corpus."""
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import facts as F
import fact_rotation as R
import update_launch as U

ROWS = json.loads((Path(__file__).parent / 'fixtures/launches.json').read_text())

def visible(text):
    return {'lg_slot_c_label': 'DID YOU KNOW?', 'lg_slot_c_text': text}

class RotationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'history.json'

    def emit(self, rocket, mission, now):
        deck = R.FactRotation(self.path)
        text = deck.propose(rocket, mission, now)
        deck.publish(visible(text))
        return text, deck.state['current']['pool']

    def test_general_coverage_across_missions_and_reload(self):
        rocket = next(r['launch']['rocket']['configuration']['name'] for r in ROWS
                      if 'Kuaizhou' in r['launch']['name'])
        _, specific, general = F.fact_pools(rocket)
        self.assertFalse(specific)
        emitted = [self.emit(rocket, str(i), i * R.HOLD_SECONDS)[0]
                   for i in range(len(general) * 2)]
        self.assertEqual(set(emitted[:len(general)]), set(general))
        self.assertEqual(set(emitted[len(general):]), set(general))
        self.assertNotEqual(emitted[len(general)-1], emitted[len(general)])

    def test_family_balance_and_alias_continuity(self):
        rockets = ['Long March 4B', 'Long March 4C']
        a, specific, general = F.fact_pools(rockets[0])
        b, _, _ = F.fact_pools(rockets[1])
        self.assertEqual(a, b)
        emitted = [self.emit(rockets[i % 2], str(i), i * R.HOLD_SECONDS)
                   for i in range(len(general) * 2)]
        self.assertEqual([pool == 'general' for _, pool in emitted], [False, True]*len(general))
        self.assertEqual({text for text, pool in emitted if pool == 'general'}, set(general))
        family = [text for text, pool in emitted if pool != 'general']
        self.assertEqual(set(family[:len(specific)]), set(specific))

    def test_hold_and_new_mission(self):
        first, _ = self.emit('Kuaizhou 11', 'one', 0)
        before = self.path.read_bytes()
        self.assertEqual(self.emit('Kuaizhou 11', 'one', R.HOLD_SECONDS-1)[0], first)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertNotEqual(self.emit('Kuaizhou 11', 'one', R.HOLD_SECONDS)[0], first)
        second = R.FactRotation(self.path).state['current']['id']
        self.emit('Kuaizhou 11', 'two', R.HOLD_SECONDS+1)
        self.assertNotEqual(R.FactRotation(self.path).state['current']['id'], second)

    def test_hidden_and_wrong_card_do_not_consume(self):
        deck = R.FactRotation(self.path)
        text = deck.propose('Kuaizhou 11', 'one', 0)
        self.assertFalse(deck.publish({'rocket_fact': text}))
        self.assertFalse(deck.publish({'slot_b_label': 'LAUNCH CADENCE', 'slot_b_text': text}))
        self.assertFalse(self.path.exists())
        later = R.FactRotation(self.path)
        self.assertEqual(later.propose('Kuaizhou 11', 'two', R.HOLD_SECONDS*20), text)
        self.assertTrue(later.publish(visible(text)))

    def test_catalog_edits_keep_remaining_entries(self):
        _, _, general = F.fact_pools('Kuaizhou 11')
        with patch.object(R, 'fact_pools', return_value=(None, [], general[:3])):
            first, _ = self.emit('', 'one', 0)
        with patch.object(R, 'fact_pools', return_value=(None, [], general[:4])):
            following = [self.emit('', str(i), i*R.HOLD_SECONDS)[0] for i in range(1,4)]
        self.assertEqual(set([first]+following), set(general[:4]))

    def test_spacing_aliases_share_the_family(self):
        for name in ['Zhuque-3', 'Gravity-1', 'Ceres-2']:
            self.assertEqual(F.fact_pools(name), F.fact_pools(name.replace('-', ' ')))

    def test_corruption_is_not_silently_overwritten(self):
        self.path.write_text('{broken')
        with self.assertRaises(ValueError):
            R.FactRotation(self.path)
        self.assertEqual(self.path.read_text(), '{broken')

    def test_family_catalog_and_ids(self):
        for row in ROWS:
            name = row['launch']['rocket']['configuration']['name']
            key, specific, general = F.fact_pools(name)
            self.assertTrue(general)
            self.assertEqual(len(set(specific+general)), len(specific+general))
            if specific:
                self.assertTrue(key)
            self.assertEqual(len({R.fact_id(t) for t in specific+general}), len(specific+general))

class IntegrationTests(unittest.TestCase):
    def run_main(self, row, upcoming=None):
        import os
        now = datetime.fromisoformat(row['launch']['net'].replace('Z','+00:00'))
        now += timedelta(minutes=30) if row['mode']=='POST_LAUNCH' else -timedelta(hours=2)
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now if tz else now.replace(tzinfo=None)
        previous = [row['launch']] if row['mode']=='POST_LAUNCH' else []
        following = upcoming if upcoming is not None else ([row['launch']] if not previous else [])
        Path('upcoming.json').write_text(json.dumps({'results':following}))
        Path('previous.json').write_text(json.dumps({'results':previous}))
        with patch.object(U,'datetime',Clock), patch.multiple(U,get_booster_history=lambda *a:None,get_fleet=lambda *a:None,get_docking=lambda *a,**k:None,get_pad_first_year=lambda *a:None):
            self.assertEqual(U.main(),0)
        return json.loads(Path('launch.json').read_text())

    def test_main_publishes_only_visible_fact(self):
        import os
        original = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                output = self.run_main(copy.deepcopy(ROWS[0]))
                self.assertTrue(any(v=='DID YOU KNOW?' for k,v in output.items() if k.endswith('_label')))
                state = json.loads(Path(R.STATE_PATH).read_text())
                self.assertEqual(state['current']['id'],R.fact_id(output['rocket_fact']))
                before = Path(R.STATE_PATH).read_bytes()
                self.run_main(copy.deepcopy(ROWS[0]))
                self.assertEqual(Path(R.STATE_PATH).read_bytes(), before)
            finally:
                os.chdir(original)

    def test_failed_output_does_not_consume(self):
        import os
        original = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                with patch.object(U.json, 'dump', side_effect=OSError('output unavailable')):
                    with self.assertRaises(OSError):
                        self.run_main(copy.deepcopy(ROWS[0]))
                self.assertFalse(Path(R.STATE_PATH).exists())
            finally:
                os.chdir(original)

    def test_bad_history_does_not_block_mission_or_overwrite_it(self):
        import os
        original = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                Path('boosters').mkdir()
                Path(R.STATE_PATH).write_text('{broken')
                output = self.run_main(copy.deepcopy(ROWS[0]))
                self.assertTrue(output['name'])
                self.assertEqual(Path(R.STATE_PATH).read_text(), '{broken')
            finally:
                os.chdir(original)

    def test_hidden_current_and_next_processing_do_not_consume(self):
        import os
        original = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                output = self.run_main(copy.deepcopy(ROWS[4]))
                self.assertFalse(any(v=='DID YOU KNOW?' for k,v in output.items() if k.endswith('_label')))
                self.assertFalse(Path(R.STATE_PATH).exists())
                with patch.object(R.FactRotation,'propose',autospec=True,return_value=F.get_rocket_fact('Falcon 9')) as propose:
                    self.run_main(copy.deepcopy(ROWS[42]), [copy.deepcopy(ROWS[0]['launch'])])
                    self.assertEqual(propose.call_count,1)
                    self.assertEqual(propose.call_args.args[2], ROWS[42]['launch']['id'])
            finally:
                os.chdir(original)

if __name__ == '__main__':
    unittest.main()
