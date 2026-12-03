from dataclasses import dataclass

from radio_http import APIError, integer


@dataclass(frozen=True)
class SourceFrame:
    position: int
    sample: int


def validate_frame_sequence(start, end, frames):
    integer(start, 'start')
    integer(end, 'end')
    if start > end:
        raise APIError(422, 'source range is empty')

    by_position = {}
    for frame in frames:
        position = integer(frame.position, 'position')
        integer(frame.sample, 'sample')
        if not start <= position <= end or position in by_position:
            raise APIError(422, 'frame position is outside the range or repeated')
        by_position[position] = frame
    if len(by_position) != end - start + 1:
        raise APIError(422, 'source has missing frames')
    return tuple(by_position[position] for position in sorted(by_position))
