import json
from dataclasses import dataclass

from program.preview import preview_show, render_beats
from program.schedule import ProgramSchedule, ScheduledBeat
from program.windows import ShowWindow, validate_window
from radio_http import APIError, identifier


@dataclass(frozen=True)
class ReleasedShow:
    show: str
    caller: str
    station: str
    schedule: ProgramSchedule

    def as_payload(self, mode):
        window = self.schedule.window
        return {
            'show': self.show,
            'caller': self.caller,
            'station': self.station,
            'start': window.start,
            'end': window.end,
            'delay': window.delay,
            'station_start': window.station_start,
            'mode': mode,
            'beats': render_beats(self.schedule),
        }


def init_program_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS program_releases (
            show TEXT PRIMARY KEY,
            caller TEXT NOT NULL REFERENCES source_tracks(source),
            station TEXT NOT NULL REFERENCES source_tracks(source),
            start INTEGER NOT NULL,
            end INTEGER NOT NULL CHECK (end >= start),
            delay INTEGER NOT NULL CHECK (delay >= 0),
            station_start INTEGER NOT NULL,
            beats TEXT NOT NULL
        )
    ''')


def read_released_show(db, show):
    row = db.execute('SELECT * FROM program_releases WHERE show = ?', (show,)).fetchone()
    if row is None:
        return None
    window = ShowWindow(row['start'], row['end'], row['delay'], row['station_start'])
    beats = tuple(ScheduledBeat.from_payload(item) for item in json.loads(row['beats']))
    return ReleasedShow(show, row['caller'], row['station'], ProgramSchedule(window, beats))


def _check_parameters(existing, caller, station, window):
    if (existing.caller, existing.station, existing.schedule.window) != (caller, station, window):
        raise APIError(409, 'program already released with different parameters')
    return existing


def release_show(db, show, caller, station, window):
    with db:
        db.execute('BEGIN IMMEDIATE')
        existing = read_released_show(db, show)
        if existing is not None:
            return _check_parameters(existing, caller, station, window)

        schedule = preview_show(db, caller, station, window)
        db.execute('INSERT INTO program_releases VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                   (show, caller, station, window.start, window.end, window.delay,
                    window.station_start, json.dumps(render_beats(schedule))))
        return ReleasedShow(show, caller, station, schedule)


def handle_program_request(db, payload):
    show = identifier(payload.get('show'), 'show')
    caller = identifier(payload.get('caller'), 'caller')
    station = identifier(payload.get('station'), 'station')
    window = validate_window(payload.get('start'), payload.get('end'),
                             payload.get('delay'), payload.get('station_start'))
    mode = payload.get('mode')
    if mode == 'release':
        return release_show(db, show, caller, station, window).as_payload(mode)
    if mode == 'preview':
        existing = read_released_show(db, show)
        if existing is not None:
            return _check_parameters(existing, caller, station, window).as_payload(mode)
        schedule = preview_show(db, caller, station, window)
        return ReleasedShow(show, caller, station, schedule).as_payload(mode)
    raise APIError(422, 'mode must be preview or release')
