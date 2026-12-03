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

    def as_payload(self):
        return {'show': self.show, 'request': self.request, 'receipt': self.receipt,
                **self.frame.as_payload()}

    @classmethod
    def from_payload(cls, payload):
        row = object_value(payload)
        return cls(identifier(row.get('show'), 'show'),
                   identifier(row.get('request'), 'request'),
                   identifier(row.get('receipt'), 'receipt'),
                   ScheduledBeat.from_payload(row))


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


def record_receipt(db, event: OutputEvent, request):
    receipt = AirReceipt(event.show, request, f'receipt-{event.sequence}', event.frame)
    db.execute('INSERT INTO air_receipts VALUES (?, ?, ?, ?)',
               (event.sequence, receipt.show, receipt.request, receipt.receipt))
    return receipt


RECEIPT_ROWS = '''
    SELECT r.show, r.request, r.receipt, o.beat, o.kind, o.source, o.position, o.sample
    FROM air_receipts AS r
    JOIN air_output AS o ON o.sequence = r.sequence AND o.show = r.show
'''


def _receipt(row):
    return AirReceipt(row['show'], row['request'], row['receipt'], ScheduledBeat(*row[3:]))


def read_receipt(db, show, request):
    row = db.execute(RECEIPT_ROWS + ' WHERE r.show = ? AND r.request = ?',
                     (show, request)).fetchone()
    return None if row is None else _receipt(row)


def list_show_receipts(db, show):
    rows = db.execute(RECEIPT_ROWS + ' WHERE r.show = ? ORDER BY o.sequence', (show,))
    return tuple(_receipt(row) for row in rows)
