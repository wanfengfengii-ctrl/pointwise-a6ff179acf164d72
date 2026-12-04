from radio_http import request_json
from tests.support import SimulcastTestCase, fixture_registration, parameters


class SimulcastRegistrationTests(SimulcastTestCase):
    def test_registration_reports_policy_and_guards_beats(self):
        registered = self.register()
        self.assertEqual(registered, {'simulcast': 'pair', 'policy': 'at_desk'})
        self.assertEqual(self.register(), registered)
        for show in ('A', 'B'):
            for beat in (21, 22):
                status, payload = self.radio.dispatch(beat, show=show)
                self.assertEqual(status, 409, payload)
        self.dispatch_ordinary(20)
        self.expect_status(200, self.radio.dispatch(23, show='A'))
        self.expect_status(200, self.radio.dispatch(23, show='B'))

    def test_repeated_or_conflicting_registration_numbers(self):
        payload = fixture_registration()
        self.expect_status(200, self.radio.simulcast(payload))
        differing = {**payload, 'legs': [dict(payload['legs'][0], site='north'),
                                         dict(payload['legs'][1], show='A')]}
        self.expect_status(409, self.radio.simulcast(differing))
        changed = {**payload, 'request': 'pair', 'legs': [
            dict(payload['legs'][0], openings=[
                dict(payload['legs'][0]['openings'][0], tails=[
                    {'source': 'Y', 'position': 7}])]),
            payload['legs'][1]]}
        self.expect_status(409, self.radio.simulcast(changed))
        self.expect_status(200, self.radio.simulcast(payload))

    def test_no_common_tail_is_rejected_and_shows_stay_ordinary(self):
        self.expect_status(409, self.radio.simulcast(fixture_registration(no_match=True)))
        for beat in (20, 21, 22, 23):
            self.dispatch_ordinary(beat)
        for beat in (20, 21, 22, 23):
            self.play_ordinary(beat)
        self.radio.to_air.server.point_at(self.radio.stations['north'].url)
        self.expect_status(200, self.radio.finish(show='A'))
        self.radio.to_air.server.point_at(self.radio.stations['south'].url)
        self.expect_status(200, self.radio.finish(show='B'))

    def test_show_already_dispatched_cannot_join(self):
        payload = fixture_registration()
        status, body = self.radio.dispatch(20, show='A')
        self.assertIn(status, (200, 202), body)
        self.expect_status(409, self.radio.simulcast(payload))

    def test_registration_requirements_and_closed_ordinary_routes(self):
        self.register()
        self.dispatch_ordinary(20)
        self.play_ordinary(20)
        self.install_both()
        self.expect_status(409, self.radio.play_opening('south', 'B', 21, 'A1'))
        opening = self.expect_status(200, self.radio.play_opening('north', 'A', 21, 'A1'))
        self.assertEqual((opening['simulcast'], opening['opening']), ('pair', 'A1'))
        self.assertEqual(opening, self.expect_status(
            200, self.radio.play_opening('north', 'A', 21, 'A1', request='A-opening-21')))
        self.expect_status(409, self.radio.play_opening('north', 'A', 21, 'A2', request='again'))
        self.expect_status(202, self.radio.play_tail('north', 'A', 22, request='early'))
        for show in ('A', 'B'):
            self.expect_status(409, request_json(
                self.radio.director.url, '/closeouts', {'show': show}))
        self.assertEqual(self.radio.simulcast_info('pair', site='south'),
                         (200, {'simulcast': 'pair', 'policy': 'at_desk'}))
        self.expect_status(404, self.radio.simulcast_info('missing'))
