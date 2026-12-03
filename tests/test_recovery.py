from concurrent.futures import ThreadPoolExecutor

from air.shows import read_air_show
from radio_http import open_database
from tests.support import RadioTestCase, parameters, track


class RecoveryTests(RadioTestCase):
    def test_initialization_preserves_catalog_release_and_queue(self):
        self.register_tracks()
        original = self.release_program()
        self.expect_status(200, self.radio.dispatch(20))
        self.expect_status(200, self.radio.dispatch(21))
        self.radio.restart()
        preview = self.expect_status(200, self.radio.program(parameters(mode='preview')))
        self.assertEqual(preview['beats'], original['beats'])
        fresh_preview = self.expect_status(200, self.radio.program(parameters(show='new', mode='preview')))
        self.assertEqual(fresh_preview['beats'], original['beats'])
        self.expect_status(409, self.radio.source(track('calls', 'caller', 10, [1, 0, 73])))
        self.expect_status(200, self.radio.source(track('late-calls', 'caller', 30, [53])))
        self.radio.stop_director()
        self.assertEqual(self.expect_status(200, self.radio.play(20))['sample'], 71)
        self.assertEqual(self.expect_status(200, self.radio.play(21))['sample'], 90)
        self.assertEqual(self.expect_status(202, self.radio.play(22))['status'], 'waiting')
        self.radio.start_director()
        late = self.release_program(show='late', caller='late-calls')
        self.assertEqual((late['beats'][0]['position'], late['beats'][0]['sample']), (30, 53))
        self.expect_status(200, self.radio.dispatch(22))
        self.assertEqual(self.expect_status(200, self.radio.play(22))['sample'], 0)

    def test_atomic_commit_when_receipt_write_fails(self):
        self.register_tracks()
        self.release_program()
        self.expect_status(200, self.radio.dispatch(20))
        with open_database(self.radio.air_db) as db, db:
            db.execute('''
                CREATE TRIGGER interrupt_receipt BEFORE INSERT ON air_receipts
                BEGIN SELECT RAISE(ABORT, 'exercise interruption before receipt'); END
            ''')
        self.expect_status(500, self.radio.play(20))
        self.radio.stop_air()
        with open_database(self.radio.air_db) as db, db:
            self.assertEqual(read_air_show(db, 'evening').current, 20)
            db.execute('DROP TRIGGER interrupt_receipt')
        self.radio.start_air()
        self.expect_status(404, self.radio.receipt('air-20'))
        self.assertEqual(self.radio.output(), ())
        receipt = self.expect_status(200, self.radio.play(20))
        self.assertEqual((receipt['beat'], receipt['sample']), (20, 71))
        self.assertEqual(receipt, self.expect_status(200, self.radio.receipt('air-20')))
        self.assertEqual(len(self.radio.output()), 1)
        with open_database(self.radio.air_db) as db:
            self.assertEqual(read_air_show(db, 'evening').current, 21)

    def test_concurrent_replay_delivers_one_output(self):
        self.register_tracks()
        self.release_program()
        self.expect_status(200, self.radio.dispatch(20))
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(self.radio.play, 20) for _ in range(2)]
            first, second = [self.expect_status(200, future.result()) for future in futures]
        self.assertEqual(first, second)
        self.assertEqual(len(self.radio.output()), 1)
        self.assertEqual(self.expect_status(202, self.radio.play(21))['beat'], 21)
