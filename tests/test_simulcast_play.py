from radio_http import request_json
from tests.support import SimulcastTestCase


class SimulcastPlayTests(SimulcastTestCase):
    def test_full_at_desk_path_and_closeout(self):
        self.ready_for_protected_beats()
        for site, show in (('north', 'A'), ('south', 'B')):
            self.expect_status(202, self.radio.play_tail(site, show, 22))
        self.expect_status(202, self.radio.simulcast_closeout('pair'))
        decision, prepared = self.finalize_tails()
        self.assertEqual(decision['tail'], {'source': 'Y', 'position': 7, 'sample': 55})
        self.assertEqual(prepared['north']['decision'], decision['decision'])
        self.assertEqual(prepared['south']['decision'], decision['decision'])
        self.play_tails()
        self.expect_status(202, self.radio.simulcast_closeout('pair'))
        self.finish_legs()
        signed = self.expect_status(200, self.radio.simulcast_closeout('pair'))
        self.assertEqual((signed['decision'], signed['tail']),
                         (decision['decision'], decision['tail']))
        self.assertEqual({leg['site'] for leg in signed['legs']}, {'north', 'south'})
        for leg in signed['legs']:
            self.assertEqual((leg['opening_beat'], leg['tail_beat']), (21, 22))
            self.assertIn('opening', leg['opening_receipt'])
            self.assertEqual(leg['tail_receipt']['decision'], decision['decision'])
        self.radio.restart()
        self.assertEqual(signed, self.expect_status(
            200, self.radio.simulcast_closeout('pair')))
        self.expect_status(409, self.radio.simulcast_closeout('pair', request='other'))
        self.assertEqual(signed, self.expect_status(
            200, request_json(self.radio.director.url, '/simulcasts/pair/closeout')))

    def test_sites_choose_openings_independently_after_disconnect(self):
        self.register()
        self.install_both()
        self.dispatch_ordinary(20)
        self.play_ordinary(20)
        self.radio.stop_director()
        self.radio.stop_site('south')
        opening = self.expect_status(200, self.radio.play_opening('north', 'A', 21, 'A1'))
        self.assertEqual((opening['source'], opening['sample']), ('A1', 11))
        self.expect_status(202, self.radio.play_tail('north', 'A', 22, request='A-tail-22'))
        self.radio.start_director()
        self.radio.restart_site('south')
        opening = self.expect_status(200, self.radio.play_opening('south', 'B', 21, 'B2'))
        self.assertEqual((opening['source'], opening['sample']), ('B2', 22))
        self.expect_status(202, self.radio.play_tail('south', 'B', 22, request='B-tail-22'))
        decision, prepared = self.finalize_tails()
        self.expect_status(200, self.radio.play_tail('north', 'A', 22, request='A-tail-22'))
        self.expect_status(200, self.radio.play_tail('south', 'B', 22, request='B-tail-22'))
        self.finish_legs()
        signed = self.expect_status(200, self.radio.simulcast_closeout('pair'))
        self.assertEqual(signed['legs'][0]['opening_receipt']['opening'], 'A1')
        self.assertEqual(signed['legs'][1]['opening_receipt']['opening'], 'B2')

    def test_by_openings_policy_uses_the_fixed_commitment(self):
        self.radio.stop_director()
        self.radio.policy = 'by_openings'
        self.radio.start_director()
        self.register()
        self.install_both()
        self.dispatch_ordinary(20)
        self.play_ordinary(20)
        self.play_openings(first='A1', second='B1')
        self.expect_status(202, self.radio.simulcast_closeout('pair'))
        decision = self.expect_status(200, self.radio.decision(
            'pair', 'decide', {'source': 'X', 'position': 7}))
        self.assertIn(decision['tail']['source'], ('X', 'W'))
        for site in ('north', 'south'):
            self.expect_status(200, self.radio.prepare_tail('pair', f'prep-{site}', site))
        self.play_tails()
        self.finish_legs()
        self.expect_status(200, self.radio.simulcast_closeout('pair'))
