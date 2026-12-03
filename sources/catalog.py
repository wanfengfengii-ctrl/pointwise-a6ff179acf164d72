from dataclasses import dataclass

from sources.frames import SourceFrame


@dataclass(frozen=True)
class FrozenTrack:
    source: str
    kind: str
    start: int
    end: int
    frames: tuple[SourceFrame, ...]

    def as_payload(self):
        return {
            'source': self.source,
            'kind': self.kind,
            'start': self.start,
            'end': self.end,
            'frames': [{'position': row.position, 'sample': row.sample}
                       for row in self.frames],
        }


def init_source_schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS source_tracks (
            source TEXT PRIMARY KEY,
            kind TEXT NOT NULL CHECK (kind IN ('caller', 'station')),
            start INTEGER NOT NULL,
            end INTEGER NOT NULL CHECK (end >= start)
        );
        CREATE TABLE IF NOT EXISTS source_frames (
            source TEXT NOT NULL REFERENCES source_tracks(source),
            position INTEGER NOT NULL,
            sample INTEGER NOT NULL,
            PRIMARY KEY (source, position)
        );
    ''')


def read_frozen_track(db, source):
    track = db.execute(
        'SELECT source, kind, start, end FROM source_tracks WHERE source = ?', (source,)
    ).fetchone()
    if track is None:
        return None
    rows = db.execute(
        'SELECT position, sample FROM source_frames WHERE source = ? ORDER BY position',
        (source,),
    )
    return FrozenTrack(*track, tuple(SourceFrame(*row) for row in rows))


def insert_frozen_track(db, track):
    db.execute('INSERT INTO source_tracks VALUES (?, ?, ?, ?)',
               (track.source, track.kind, track.start, track.end))
    db.executemany('INSERT INTO source_frames VALUES (?, ?, ?)',
                   ((track.source, frame.position, frame.sample) for frame in track.frames))
