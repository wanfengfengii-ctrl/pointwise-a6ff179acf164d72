from radio_http import PeerUnavailable, request_json
from tests.support import FaultRelay, RunningServer, SimulcastTestCase


class SimulcastRecoveryTests(SimulcastTestCase):
    def _signed(self):
        self.ready_for_protected_beats()
        decision, prepared = self.finalize_tails()
        self.play_tails()
        self.finish_legs()
        signed = self.expect_status(200, self.radio.simulcast_closeout('pair'))
        return decision, signed

    def test_lost_relay_reply_keeps_original_tail_receipt(self):
        self.ready_for_protected_beats()
        decision, _ = self.finalize_tails()
        client_relay = RunningServer(FaultRelay())
        self.addCleanup(client_relay.close)
        client_relay.server.point_at(self.radio.stations['north'].url)
        client_relay.server.arm('/air', 'drop_reply')
        with self.assertRaises(PeerUnavailable):
            request_json(client_relay.url, '/air', {
                'show': 'A', 'beat': 22, 'request': 'A-tail-22'})
        original = self.expect_status(200, self.radio.station_receipt('north', 'A', 'A-tail-22'))
        self.assertEqual(original['decision'], decision['decision'])
        self.radio.stop_director()
        self.radio.stop_site('south')
        self.radio.restart_site('north')
        self.assertEqual(original, self.expect_status(
            200, self.radio.station_receipt('north', 'A', 'A-tail-22')))
        self.assertEqual(original, self.expect_status(
            200, self.radio.play_tail('north', 'A', 22, request='A-tail-22')))
        self.expect_status(409, self.radio.play_tail('north', 'A', 22, request='other-22'))

    def test_pending_peer_can_only_realize_the_same_decision(self):
        self.ready_for_protected_beats()
        decision = self.expect_status(200, self.radio.decision(
            'pair', 'decide', {'source': 'Y', 'position': 7}))
        prepared_north = self.expect_status(200, self.radio.prepare_tail(
            'pair', 'north-prep', 'north'))
        self.expect_status(202, self.radio.play_tail('south', 'B', 22, request='B-tail-22'))
        self.radio.block_desk_link()
        self.expect_status(202, self.radio.prepare_tail('pair', 'blocked', 'south'))
        self.expect_status(200, self.radio.play_tail('north', 'A', 22, request='A-tail-22'))
        self.radio.restore_desk_link()
        prepared_south = self.expect_status(
            200, self.radio.prepare_tail('pair', 'resume', 'south'))
        self.assertEqual(prepared_south['decision'], prepared_north['decision'])
        self.assertEqual(prepared_south['tail'], prepared_north['tail'])
        self.expect_status(409, self.radio.decision(
            'pair', 'other', {'source': 'X', 'position': 7}))
        self.expect_status(200, self.radio.play_tail('south', 'B', 22, request='B-tail-22'))
        self.finish_legs()
        signed = self.expect_status(200, self.radio.simulcast_closeout('pair'))
        self.assertEqual(signed['tail'], decision['tail'])

    def test_successful_numbers_replay_after_restart(self):
        decision, signed = self._signed()
        self.radio.restart()
        self.assertEqual({'simulcast': 'pair', 'policy': 'at_desk'},
                         self.expect_status(200, self.radio.simulcast_info('pair')))
        self.expect_status(200, self.radio.install('pair', 'install-north', 'north'))
        self.expect_status(200, self.radio.prepare_tail('pair', 'prepare-north', 'north'))
        self.assertEqual(decision, self.expect_status(
            200, self.radio.decision('pair', 'decide', {'source': 'Y', 'position': 7})))
        self.expect_status(409, self.radio.decision(
            'pair', 'decide', {'source': 'Z', 'position': 7}))
        self.assertEqual(signed, self.expect_status(200, self.radio.simulcast_closeout('pair')))
        self.expect_status(409, self.radio.simulcast_closeout('pair', request='other'))
        self.expect_status(404, request_json(
            self.radio.director.url, '/simulcasts/missing/closeout'))

    def test_wrong_site_and_show_receipts_cannot_substitute(self):
        self.ready_for_protected_beats(first='A1', second='B2')
        self.expect_status(409, self.radio.decision(
            'pair', 'bad', {'source': 'Q', 'position': 7}))
        self.expect_status(409, self.radio.decision(
            'pair', 'cross', {'source': 'Z', 'position': 7}))
        self.expect_status(202, self.radio.simulcast_closeout('pair'))
