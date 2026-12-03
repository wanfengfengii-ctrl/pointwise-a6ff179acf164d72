from dataclasses import dataclass

from dispatch.commands import DispatchCommand
from program.schedule import ScheduledBeat


@dataclass(frozen=True)
class OutputEvent:
    sequence: int
    show: str
    frame: ScheduledBeat


def init_output_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS air_output (
            sequence INTEGER PRIMARY KEY,
            show TEXT NOT NULL,
            beat INTEGER NOT NULL,
            kind TEXT NOT NULL,
            source TEXT,
            position INTEGER,
            sample INTEGER NOT NULL,
            UNIQUE (show, beat),
            FOREIGN KEY (show, beat) REFERENCES inbox_slots(show, beat)
        )
    ''')


def append_output(db, command: DispatchCommand):
    frame = command.frame
    cursor = db.execute('''
        INSERT INTO air_output (show, beat, kind, source, position, sample)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (command.show, frame.beat, frame.kind, frame.source, frame.position, frame.sample))
    return OutputEvent(cursor.lastrowid, command.show, frame)


def read_output_log(db, show):
    rows = db.execute('''
        SELECT sequence, show, beat, kind, source, position, sample
        FROM air_output WHERE show = ? ORDER BY sequence
    ''', (show,))
    return tuple(OutputEvent(row['sequence'], row['show'], ScheduledBeat(*row[2:]))
                 for row in rows)
