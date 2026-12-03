from radio_http import request_json
from tests.support import RadioTestCase


class DispatchTests(RadioTestCase):
    def test_dispatch_number_binds_original_content(self):
        self.register_tracks()
        self.release_program()
        self.expect_status(404, self.radio.dispatch(20, show='unknown'))
        self.expect_status(422, self.radio.dispatch(19, request='send'))
        result = self.expect_status(200, self.radio.dispatch(20, request='send'))
        self.assertEqual(result['command'], {
            'show': 'evening', 'request': 'send', 'start': 20, 'end': 23,
            'frame': {'beat': 20, 'source': 'calls', 'position': 10, 'kind': 'caller', 'sample': 71},
        })
        self.expect_status(409, self.radio.dispatch(21, request='send'))
        self.expect_status(409, self.radio.dispatch(99, request='send'))
        self.assertEqual(result, self.expect_status(200, self.radio.dispatch(20, request='send')))
        different = {**result['command'], 'request': 'wrong-content',
                     'frame': {**result['command']['frame'], 'sample': 55}}
        self.expect_status(409, request_json(self.radio.air.url, '/internal/inbox', different))
        alias = self.expect_status(200, self.radio.dispatch(20, request='alias'))
        self.assertEqual(result['command']['frame'], alias['command']['frame'])
        actual = self.expect_status(200, self.radio.play(20))
        self.assertEqual(actual['sample'], 71)
        self.assertEqual(len(self.radio.output()), 1)

    def test_held_dispatch_is_retried_by_original_number_after_restart(self):
        self.register_tracks()
        self.release_program()
        self.expect_status(200, self.radio.dispatch(21))
        self.radio.to_air.server.arm('/internal/inbox', 'hold')
        pending = self.expect_status(202, self.radio.dispatch(20))
        self.assertEqual(pending['status'], 'pending')
        self.expect_status(202, self.radio.play(20))
        self.expect_status(404, self.radio.receipt('air-20'))
        self.radio.restart()
        self.expect_status(409, self.radio.dispatch(21, request='send-20'))
        accepted = self.expect_status(200, self.radio.dispatch(20))
        self.assertEqual(accepted['command'], pending['command'])
        self.assertEqual(self.expect_status(200, self.radio.play(20))['sample'], 71)
        self.assertEqual(accepted, self.expect_status(200, self.radio.to_air.server.release()))
        self.expect_status(409, self.radio.play(20, request='duplicate-20'))
        self.assertEqual(self.expect_status(200, self.radio.play(21))['sample'], 90)
        self.assertEqual([event.frame.beat for event in self.radio.output()], [20, 21])

    def test_admission_reply_lost_after_commit(self):
        self.register_tracks()
        self.release_program()
        self.radio.to_air.server.arm('/internal/inbox', 'drop_reply')
        pending = self.expect_status(202, self.radio.dispatch(20))
        self.assertEqual(pending['status'], 'pending')
        self.radio.restart()
        receipt = self.expect_status(200, self.radio.play(20))
        self.assertEqual(receipt['sample'], 71)
        accepted = self.expect_status(200, self.radio.dispatch(20))
        self.assertEqual(accepted['status'], 'accepted')
        self.assertEqual(accepted['command'], pending['command'])
        self.expect_status(409, self.radio.play(20, request='late-20'))
        self.assertEqual(len(self.radio.output()), 1)
        self.radio.stop_air()
        self.assertEqual(accepted, self.expect_status(200, self.radio.dispatch(20)))
