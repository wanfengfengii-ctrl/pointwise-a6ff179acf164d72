from radio_http import PeerUnavailable
from tests.support import RadioTestCase


class AirTests(RadioTestCase):
    def test_frozen_order(self):
        self.register_tracks()
        self.release_program()
        self.expect_status(200, self.radio.dispatch(21))
        self.expect_status(409, self.radio.play(21))
        self.expect_status(404, self.radio.receipt('air-21'))
        self.expect_status(200, self.radio.dispatch(20))
        first = self.expect_status(200, self.radio.play(20))
        second = self.expect_status(200, self.radio.play(21))
        self.assertEqual([(row['beat'], row['source'], row['position'], row['sample'])
                          for row in (first, second)],
                         [(20, 'calls', 10, 71), (21, 'ident', 0, 90)])
        self.assertEqual([(row.frame.beat, row.frame.sample) for row in self.radio.output()],
                         [(20, 71), (21, 90)])

    def test_wait_for_current_frame(self):
        self.register_tracks()
        self.release_program()
        self.expect_status(404, self.radio.play(20, show='unknown'))
        self.expect_status(409, self.radio.play(21, request='current'))
        waiting = self.expect_status(202, self.radio.play(20, request='current'))
        self.assertEqual(waiting, {'show': 'evening', 'request': 'current', 'beat': 20,
                                   'status': 'waiting'})
        self.expect_status(404, self.radio.receipt('current'))
        self.expect_status(409, self.radio.play(21, request='current'))
        self.assertEqual(self.radio.output(), ())
        self.expect_status(200, self.radio.dispatch(20))
        receipt = self.expect_status(200, self.radio.play(20, request='current'))
        self.assertEqual((receipt['beat'], receipt['sample']), (20, 71))
        self.assertEqual((receipt['kind'], receipt['position']), ('caller', 10))
        self.expect_status(409, self.radio.play(20, request='fresh'))
        self.assertEqual(len(self.radio.output()), 1)

    def test_recover_after_lost_reply(self):
        self.register_tracks()
        self.release_program()
        self.expect_status(200, self.radio.dispatch(20))
        self.expect_status(200, self.radio.dispatch(21))
        self.radio.to_air.server.arm('/air', 'drop_reply')
        with self.assertRaises(PeerUnavailable):
            self.radio.play(20, via_relay=True)
        original = self.expect_status(200, self.radio.receipt('air-20'))
        self.assertEqual((original['beat'], original['sample'], original['position']), (20, 71, 10))
        self.radio.stop_air()
        self.radio.start_air()
        self.assertEqual(original, self.expect_status(200, self.radio.receipt('air-20')))
        self.assertEqual(original, self.expect_status(200, self.radio.play(20)))
        self.expect_status(409, self.radio.play(21, request='air-20'))
        self.expect_status(409, self.radio.play(20, request='other-20'))
        self.assertEqual([item.frame.beat for item in self.radio.output()], [20])
        next_receipt = self.expect_status(200, self.radio.play(21))
        self.assertEqual((next_receipt['beat'], next_receipt['sample']), (21, 90))
        self.assertEqual([item.frame.beat for item in self.radio.output()], [20, 21])
