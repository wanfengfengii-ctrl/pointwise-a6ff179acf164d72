from dataclasses import dataclass

from program.schedule import ScheduledBeat
from radio_http import APIError, identifier, integer, object_value


@dataclass(frozen=True)
class DispatchCommand:
    show: str
    request: str
    start: int
    end: int
    frame: ScheduledBeat

    def as_payload(self):
        return {
            'show': self.show,
            'request': self.request,
            'start': self.start,
            'end': self.end,
            'frame': self.frame.as_payload(),
        }

    @classmethod
    def from_payload(cls, payload):
        command = object_value(payload)
        show = identifier(command.get('show'), 'show')
        request = identifier(command.get('request'), 'request')
        start = integer(command.get('start'), 'start')
        end = integer(command.get('end'), 'end')
        frame = ScheduledBeat.from_payload(command.get('frame'))
        if not start <= frame.beat <= end:
            raise APIError(422, 'dispatch beat is outside its window')
        return cls(show, request, start, end, frame)


def build_command(released, request, beat):
    schedule = released.schedule
    return DispatchCommand(released.show, request, schedule.window.start,
                           schedule.window.end, schedule.beat_at(beat))
