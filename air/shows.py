from dataclasses import dataclass

from radio_http import APIError


@dataclass(frozen=True)
class AirShow:
    show: str
    start: int
    end: int
    current: int | None


def init_air_show_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS air_shows (
            show TEXT PRIMARY KEY,
            start INTEGER NOT NULL,
            end INTEGER NOT NULL CHECK (end >= start),
            current INTEGER CHECK (current BETWEEN start AND end)
        )
    ''')


def read_air_show(db, show):
    row = db.execute('SELECT show, start, end, current FROM air_shows WHERE show = ?',
                     (show,)).fetchone()
    return None if row is None else AirShow(*row)


def remember_show(db, show, start, end):
    db.execute('''
        INSERT INTO air_shows VALUES (?, ?, ?, ?) ON CONFLICT (show) DO NOTHING
    ''', (show, start, end, start))
    current = read_air_show(db, show)
    if (current.start, current.end) != (start, end):
        raise APIError(409, 'program window disagrees with the local program')
    return current


def advance_beat(db, state):
    if state.current is None:
        raise APIError(409, 'program has already finished')
    next_beat = None if state.current == state.end else state.current + 1
    cursor = db.execute('UPDATE air_shows SET current = ? WHERE show = ? AND current = ?',
                        (next_beat, state.show, state.current))
    if cursor.rowcount != 1:
        raise APIError(409, 'program is no longer at that beat')
