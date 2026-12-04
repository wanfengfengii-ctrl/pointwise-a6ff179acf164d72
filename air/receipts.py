from dataclasses import dataclass

from air.output import OutputEvent
from program.schedule import ScheduledBeat
from radio_http import identifier, object_value


@dataclass(frozen=True)
class AirReceipt:
    show: str
    request: str
    receipt: str
    frame: ScheduledBeat
    simulcast: str | None = None
    opening: str | None = None
    decision: str | None = None

    def as_payload(self):
        payload = {'show': self.show, 'request': self.request, 'receipt': self.receipt,
                   **self.frame.as_payload()}
        if self.simulcast is not None:
            payload['simulcast'] = self.simulcast
        if self.opening is not None:
            payload['opening'] = self.opening
        if self.decision is not None:
            payload['decision'] = self.decision
        return payload

    @classmethod
    def from_payload(cls, payload):
        row = object_value(payload)
        simulcast = row.get('simulcast')
        opening = row.get('opening')
        decision = row.get('decision')
        return cls(identifier(row.get('show'), 'show'),
                   identifier(row.get('request'), 'request'),
                   identifier(row.get('receipt'), 'receipt'),
                   ScheduledBeat.from_payload(row),
                   None if simulcast is None else identifier(simulcast, 'simulcast'),
                   None if opening is None else identifier(opening, 'opening'),
                   None if decision is None else identifier(decision, 'decision'))


def init_receipt_schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS air_requests (
            show TEXT NOT NULL REFERENCES air_shows(show),
            request TEXT NOT NULL,
            beat INTEGER NOT NULL,
            PRIMARY KEY (show, request)
        );
        CREATE TABLE IF NOT EXISTS air_receipts (
            sequence INTEGER PRIMARY KEY REFERENCES air_output(sequence),
            show TEXT NOT NULL,
            request TEXT NOT NULL,
            receipt TEXT NOT NULL UNIQUE,
            simulcast TEXT,
            opening TEXT,
            decision TEXT,
            UNIQUE (show, request),
            FOREIGN KEY (show, request) REFERENCES air_requests(show, request)
        );
    ''')


def bind_air_request(db, show, request, beat):
    db.execute('INSERT INTO air_requests VALUES (?, ?, ?)', (show, request, beat))


def get_air_request(db, show, request):
    row = db.execute('SELECT beat FROM air_requests WHERE show = ? AND request = ?',
                     (show, request)).fetchone()
    return None if row is None else row['beat']


def record_receipt(db, event: OutputEvent, request, simulcast=None, opening=None,
                   decision=None):
    receipt = AirReceipt(event.show, request, f'receipt-{event.sequence}', event.frame,
                         simulcast, opening, decision)
    db.execute('INSERT INTO air_receipts (sequence, show, request, receipt, simulcast, '
               'opening, decision) VALUES (?, ?, ?, ?, ?, ?, ?)',
               (event.sequence, receipt.show, receipt.request, receipt.receipt,
                receipt.simulcast, receipt.opening, receipt.decision))
    return receipt


RECEIPT_ROWS = '''
    SELECT r.show, r.request, r.receipt, o.beat, o.kind, o.source, o.position, o.sample,
           r.simulcast, r.opening, r.decision
    FROM air_receipts AS r
    JOIN air_output AS o ON o.sequence = r.sequence AND o.show = r.show
'''


def _receipt(row):
    return AirReceipt(row['show'], row['request'], row['receipt'], ScheduledBeat(*row[3:8]),
                      row['simulcast'], row['opening'], row['decision'])


def read_receipt(db, show, request):
    row = db.execute(RECEIPT_ROWS + ' WHERE r.show = ? AND r.request = ?',
                     (show, request)).fetchone()
    return None if row is None else _receipt(row)


def list_show_receipts(db, show):
    rows = db.execute(RECEIPT_ROWS + ' WHERE r.show = ? ORDER BY o.sequence', (show,))
    return tuple(_receipt(row) for row in rows)
