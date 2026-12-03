from radio_http import APIError, identifier
from sources.catalog import FrozenTrack, insert_frozen_track, read_frozen_track
from sources.frames import validate_frame_sequence


def freeze_source(db, source, kind, start, end, frames):
    identifier(source, 'source')
    if kind not in ('caller', 'station'):
        raise APIError(422, 'kind must be caller or station')
    normalized = validate_frame_sequence(start, end, frames)
    requested = FrozenTrack(source, kind, start, end, normalized)
    with db:
        db.execute('BEGIN IMMEDIATE')
        existing = read_frozen_track(db, source)
        if existing is not None:
            if existing != requested:
                raise APIError(409, 'source is already frozen with different content')
            return existing
        insert_frozen_track(db, requested)
        return requested
