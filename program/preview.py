from program.schedule import build_schedule
from radio_http import APIError
from sources.catalog import read_frozen_track


def render_beats(schedule):
    return [beat.as_payload() for beat in schedule.beats]


def preview_show(db, caller, station, window):
    caller_track = read_frozen_track(db, caller)
    station_track = read_frozen_track(db, station)
    if caller_track is None or station_track is None:
        raise APIError(404, 'frozen source not found')
    return build_schedule(window, caller_track, station_track)
