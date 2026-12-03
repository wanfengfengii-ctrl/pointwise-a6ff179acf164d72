from tests.support import RadioTestCase, parameters, track


class ProgramTests(RadioTestCase):
    def test_station_id_reserves_its_beat(self):
        self.register_tracks(caller_start=0)
        preview = self.expect_status(200, self.radio.program(parameters(mode='preview')))
        addresses = [(row['source'], row['position']) for row in preview['beats']]
        self.assertEqual(addresses, [('calls', 0), ('ident', 0), ('calls', 1), ('calls', 2)])
        self.expect_status(404, self.radio.dispatch(20))

        # A successful preview also leaves an independent number free for different parameters.
        self.expect_status(200, self.radio.program(parameters(show='trial', mode='preview')))
        self.release_program(show='trial', end=24)
        released = self.release_program()
        self.assertEqual(preview['beats'], released['beats'])
        self.assertEqual(released, self.release_program())
        self.expect_status(409, self.radio.program(parameters(end=24)))
        self.expect_status(409, self.radio.program(parameters(end=24, mode='preview')))
        self.assertEqual(released, self.release_program())

    def test_missing_source_frame(self):
        self.expect_status(200, self.radio.source(track('ident', 'station', 0, [90])))
        corrected = track('calls', 'caller', 10, [71, 0, 73])
        gap = {**corrected, 'frames': corrected['frames'][::2]}
        self.expect_status(422, self.radio.source(gap))
        self.expect_status(404, self.radio.program(parameters()))
        self.assertEqual(corrected, self.expect_status(200, self.radio.source(corrected)))
        released = self.release_program()
        self.assertEqual([row['position'] for row in released['beats'] if row['kind'] == 'caller'],
                         [10, 11, 12])

    def test_source_duplicate_and_frozen_replay(self):
        source = track('calls', 'caller', 10, [71, 0, 73])
        frames = source['frames']
        self.expect_status(422, self.radio.source({**source, 'frames': [frames[0], *frames]}))
        self.expect_status(422, self.radio.source({**source, 'frames': [{**frames[0], 'sample': False},
                                                                       *frames[1:]]}))
        self.assertEqual(source, self.expect_status(200, self.radio.source(source)))
        replay = {**source, 'frames': list(reversed(frames))}
        self.assertEqual(source, self.expect_status(200, self.radio.source(replay)))
        self.expect_status(409, self.radio.source({**source, 'frames': [frames[0],
                           {**frames[1], 'sample': 9}, frames[2]]}))
        self.assertEqual(source, self.expect_status(200, self.radio.source(source)))

    def test_station_id_leaves_too_few_beats(self):
        self.register_tracks()
        for mode in ('preview', 'release'):
            self.expect_status(422, self.radio.program(parameters(end=22, mode=mode)))
        self.expect_status(404, self.radio.dispatch(20))
        fixed = self.release_program()
        self.assertEqual([row['sample'] for row in fixed['beats']], [71, 90, 0, 73])

    def test_station_clip_must_fit_whole_window(self):
        self.register_tracks(station=(90, 91))
        self.expect_status(422, self.radio.program(parameters(end=25, station_start=25)))
        self.expect_status(422, self.radio.program(parameters(end=25, station_start=19)))
        fixed = self.release_program(end=25, station_start=20, delay=2)
        self.assertEqual([row['sample'] for row in fixed['beats']], [90, 91, 71, 0, 73, 0])

    def test_delay_and_empty_beats_preserve_source_address(self):
        self.register_tracks(station=(90, 91))
        preview = self.expect_status(200, self.radio.program(parameters(
            end=27, delay=2, station_start=23, mode='preview')))
        actual = [(row['beat'], row['kind'], row['source'], row['position'], row['sample'])
                  for row in preview['beats']]
        self.assertEqual(actual, [
            (20, 'silence', None, None, 0), (21, 'silence', None, None, 0),
            (22, 'caller', 'calls', 10, 71), (23, 'station', 'ident', 0, 90),
            (24, 'station', 'ident', 1, 91), (25, 'caller', 'calls', 11, 0),
            (26, 'caller', 'calls', 12, 73), (27, 'silence', None, None, 0),
        ])
        release = self.release_program(end=27, delay=2, station_start=23)
        self.assertEqual(release['beats'], preview['beats'])
