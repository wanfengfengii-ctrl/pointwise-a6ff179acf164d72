from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from close.evidence import collect_evidence
from close.verify import verify_evidence
from radio_http import open_database
from tests.support import RadioTestCase


class CloseoutTests(RadioTestCase):
    def test_dispatched_last_frame_is_still_due(self):
        self.register_tracks()
        self.release_program()
        for beat in range(20, 24):
            self.expect_status(200, self.radio.dispatch(beat))
        for beat in range(20, 23):
            self.expect_status(200, self.radio.play(beat))
        pending = self.expect_status(202, self.radio.finish())
        self.assertEqual(pending, {'show': 'evening', 'status': 'pending', 'missing': [23]})
        self.expect_status(404, self.radio.closeout())
        self.expect_status(404, self.radio.receipt('air-23'))
        last = self.expect_status(200, self.radio.play(23))
        closed = self.expect_status(200, self.radio.finish())
        self.assertEqual(closed['rows'][-1]['receipt'], last['receipt'])
        self.assertEqual(closed['rows'][-1]['sample'], 73)
        self.assertEqual(closed['duration_beats'], 4)

    def test_reopen_preserves_closeout(self):
        self.register_tracks()
        self.release_program(end=25, delay=1, station_start=23)
        receipts = []
        for beat in range(20, 26):
            self.expect_status(200, self.radio.dispatch(beat))
            receipts.append(self.expect_status(200, self.radio.play(beat)))
        closed = self.expect_status(200, self.radio.finish())
        self.assertEqual(closed['duration_beats'], 6)
        self.assertEqual([(row['beat'], row['kind'], row['source'], row['position'], row['sample'])
                          for row in closed['rows']], [
            (20, 'silence', None, None, 0), (21, 'caller', 'calls', 10, 71),
            (22, 'caller', 'calls', 11, 0), (23, 'station', 'ident', 0, 90),
            (24, 'caller', 'calls', 12, 73), (25, 'silence', None, None, 0),
        ])
        receipt_ids = [row['receipt'] for row in receipts]
        self.assertEqual(len(set(receipt_ids)), 6)
        self.assertEqual([row['receipt'] for row in closed['rows']], receipt_ids)
        self.radio.restart()
        self.assertEqual(closed, self.expect_status(200, self.radio.closeout()))
        self.assertEqual(receipts[2], self.expect_status(200, self.radio.receipt('air-22')))
        self.radio.stop_air()
        self.assertEqual(closed, self.expect_status(200, self.radio.finish()))

    def test_unique_evidence_counts_a_repeated_receipt_once(self):
        self.register_tracks()
        self.release_program()
        for beat in range(20, 24):
            self.expect_status(200, self.radio.dispatch(beat))
            self.expect_status(200, self.radio.play(beat))
        with open_database(self.radio.director_db) as db:
            evidence = collect_evidence(db, self.radio.to_air.url, 'evening')
        first, second, third, fourth = evidence.receipts
        repeated = replace(evidence, receipts=(first, second, first, third, fourth))
        check = verify_evidence(repeated)
        self.assertEqual(check.missing, ())
        self.assertEqual(check.receipts, (first, second, third, fourth))
        incomplete = replace(evidence, receipts=(first, second, third, first))
        self.assertEqual(verify_evidence(incomplete).missing, (23,))
        conflicting = replace(evidence, receipts=(*evidence.receipts, replace(first, receipt='other')))
        self.assertEqual(verify_evidence(conflicting).missing, (20,))
        reversed_first = replace(evidence, receipts=(second, first, third, fourth))
        self.assertEqual(verify_evidence(reversed_first).missing, (20, 21, 22, 23))

    def test_evidence_unavailable_and_concurrent_issue(self):
        self.register_tracks()
        self.release_program()
        self.expect_status(404, self.radio.finish(show='unknown'))
        for beat in range(20, 24):
            self.expect_status(200, self.radio.dispatch(beat))
            self.expect_status(200, self.radio.play(beat))
        self.radio.to_air.server.arm('/internal/receipts/evening', 'drop_reply')
        pending = self.expect_status(202, self.radio.finish())
        self.assertIsNone(pending['missing'])
        self.expect_status(404, self.radio.closeout())
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = [executor.submit(self.radio.finish) for _ in range(2)]
            first, second = [self.expect_status(200, result.result()) for result in results]
        self.assertEqual(first, second)
        self.assertEqual(first['duration_beats'], 4)
        self.assertEqual(first, self.expect_status(200, self.radio.closeout()))
