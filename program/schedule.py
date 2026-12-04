from dataclasses import asdict, dataclass

from program.windows import ShowWindow
from radio_http import APIError, identifier, integer, object_value
from sources.catalog import FrozenTrack


@dataclass(frozen=True)
class ScheduledBeat:
    beat: int
    kind: str
    source: str | None
    position: int | None
    sample: int

    def as_payload(self):
        return asdict(self)

    @classmethod
    def from_payload(cls, payload):
        row = object_value(payload)
        beat = integer(row.get('beat'), 'beat')
        kind = row.get('kind')
        sample = integer(row.get('sample'), 'sample')
        source = row.get('source')
        position = row.get('position')
        if kind == 'silence':
            if source is not None or position is not None or sample != 0:
                raise APIError(422, 'invalid program silence')
        elif kind in ('caller', 'station'):
            identifier(source, 'source')
            integer(position, 'position')
        else:
            raise APIError(422, 'invalid beat kind')
        return cls(beat, kind, source, position, sample)


@dataclass(frozen=True)
class ProgramSchedule:
    window: ShowWindow
    beats: tuple[ScheduledBeat, ...]

    def beat_at(self, beat):
        if not self.window.start <= beat <= self.window.end:
            raise APIError(422, 'beat is outside the frozen program')
        return self.beats[beat - self.window.start]

    def find(self, beat):
        return None if not self.window.start <= beat <= self.window.end \
            else self.beats[beat - self.window.start]


def build_schedule(window: ShowWindow, caller: FrozenTrack, station: FrozenTrack):
    if caller.kind != 'caller' or station.kind != 'station':
        raise APIError(422, 'program requires a caller track and a station track')

    station_beats = window.station_beats(len(station.frames))
    eligible = max(0, window.end - window.caller_start + 1)
    occupied = max(0, station_beats.stop - max(window.caller_start, station_beats.start))
    if eligible - occupied < len(caller.frames):
        raise APIError(422, 'caller track does not fit the program window')

    station_frames = dict(zip(station_beats, station.frames))
    caller_frames = iter(caller.frames)
    scheduled = []
    for beat in range(window.start, window.end + 1):
        if beat in station_frames:
            frame = station_frames[beat]
            row = ScheduledBeat(beat, 'station', station.source, frame.position, frame.sample)
        else:
            frame = next(caller_frames, None) if beat >= window.caller_start else None
            if frame is None:
                row = ScheduledBeat(beat, 'silence', None, None, 0)
            else:
                row = ScheduledBeat(beat, 'caller', caller.source, frame.position, frame.sample)
        scheduled.append(row)
    return ProgramSchedule(window, tuple(scheduled))
