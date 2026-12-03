import json
from dataclasses import dataclass, replace

from air.shows import remember_show
from dispatch.commands import DispatchCommand
from radio_http import APIError


@dataclass(frozen=True)
class Admission:
    command: DispatchCommand

    def as_payload(self):
        return {'status': 'accepted', 'command': self.command.as_payload()}


def init_inbox_schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS inbox_slots (
            show TEXT NOT NULL REFERENCES air_shows(show),
            beat INTEGER NOT NULL,
            command TEXT NOT NULL,
            played INTEGER NOT NULL DEFAULT 0 CHECK (played IN (0, 1)),
            PRIMARY KEY (show, beat)
        );
        CREATE TABLE IF NOT EXISTS inbox_admissions (
            show TEXT NOT NULL,
            request TEXT NOT NULL,
            beat INTEGER NOT NULL,
            PRIMARY KEY (show, request),
            FOREIGN KEY (show, beat) REFERENCES inbox_slots(show, beat)
        );
    ''')


def accept_dispatch(db, command):
    show, request, beat = command.show, command.request, command.frame.beat
    with db:
        db.execute('BEGIN IMMEDIATE')
        remember_show(db, show, command.start, command.end)
        original = db.execute('''
            SELECT s.command FROM inbox_admissions AS a
            JOIN inbox_slots AS s USING (show, beat)
            WHERE a.show = ? AND a.request = ?
        ''', (show, request)).fetchone()
        if original is not None:
            accepted = DispatchCommand.from_payload(json.loads(original['command']))
            accepted = replace(accepted, request=request)
            if accepted != command:
                raise APIError(409, 'original admission has different content')
            return Admission(accepted)

        slot = db.execute('SELECT command FROM inbox_slots WHERE show = ? AND beat = ?',
                          (show, beat)).fetchone()
        if slot is None:
            db.execute('INSERT INTO inbox_slots (show, beat, command) VALUES (?, ?, ?)',
                       (show, beat, json.dumps(command.as_payload())))
        else:
            earlier = DispatchCommand.from_payload(json.loads(slot['command']))
            if earlier.frame != command.frame:
                raise APIError(409, 'beat is already bound to different content')
        db.execute('INSERT INTO inbox_admissions VALUES (?, ?, ?)', (show, request, beat))
        return Admission(command)


def read_queued_beat(db, show, beat):
    row = db.execute('''
        SELECT command FROM inbox_slots WHERE show = ? AND beat = ? AND played = 0
    ''', (show, beat)).fetchone()
    return None if row is None else DispatchCommand.from_payload(json.loads(row['command']))


def mark_played(db, show, beat):
    cursor = db.execute('''
        UPDATE inbox_slots SET played = 1 WHERE show = ? AND beat = ? AND played = 0
    ''', (show, beat))
    if cursor.rowcount != 1:
        raise APIError(409, 'beat is no longer waiting to be played')
