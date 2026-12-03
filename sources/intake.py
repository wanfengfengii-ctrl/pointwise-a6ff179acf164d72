from radio_http import APIError, object_value
from sources.frames import SourceFrame
from sources.freeze import freeze_source


def submit_source(db, payload):
    raw_frames = payload.get('frames')
    if not isinstance(raw_frames, list):
        raise APIError(422, 'frames must be a list')
    frames = []
    for item in raw_frames:
        row = object_value(item)
        frames.append(SourceFrame(row.get('position'), row.get('sample')))
    track = freeze_source(db, payload.get('source'), payload.get('kind'),
                          payload.get('start'), payload.get('end'), frames)
    return track.as_payload()
