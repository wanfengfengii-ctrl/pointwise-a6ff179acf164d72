from dataclasses import dataclass

from radio_http import APIError, integer


@dataclass(frozen=True)
class ShowWindow:
    start: int
    end: int
    delay: int
    station_start: int

    @property
    def caller_start(self):
        return self.start + self.delay

    def station_beats(self, count):
        stop = self.station_start + count
        if self.station_start < self.start or stop - 1 > self.end:
            raise APIError(422, 'station ID extends outside the program window')
        return range(self.station_start, stop)


def validate_window(start, end, delay, station_start):
    integer(start, 'start')
    integer(end, 'end')
    integer(delay, 'delay')
    integer(station_start, 'station_start')
    if start > end or delay < 0:
        raise APIError(422, 'program window must be nonempty and delay nonnegative')
    return ShowWindow(start, end, delay, station_start)
