"""Request shapes shared by the director and the broadcast sites."""
from dataclasses import dataclass

from radio_http import APIError, identifier, integer, object_value


def parse_frame(value, field):
    row = object_value(value)
    return {'source': identifier(row.get('source'), f'{field} source'),
            'position': integer(row.get('position'), f'{field} position')}


def frame_key(value):
    return value['source'], value['position']


@dataclass(frozen=True)
class OpeningOption:
    id: str
    frame: dict
    tails: tuple[dict, ...]


@dataclass(frozen=True)
class LegRequest:
    site: str
    show: str
    opening_beat: int
    openings: tuple[OpeningOption, ...]


def parse_openings(value):
    if not isinstance(value, list) or not value:
        raise APIError(422, 'openings must be a nonempty list')
    options = []
    for item in value:
        row = object_value(item)
        tails = row.get('tails')
        if not isinstance(tails, list) or not tails:
            raise APIError(422, 'tails must be a nonempty list')
        options.append(OpeningOption(identifier(row.get('id'), 'opening id'),
                                     parse_frame(row.get('frame'), 'frame'),
                                     tuple(parse_frame(tail, 'tail') for tail in tails)))
    if len({option.id for option in options}) != len(options):
        raise APIError(422, 'opening ids must be distinct within a leg')
    return tuple(options)


def parse_registration(payload):
    request = identifier(payload.get('request'), 'request')
    legs = payload.get('legs')
    if not isinstance(legs, list) or len(legs) != 2:
        raise APIError(422, 'legs must be exactly two legs')
    parsed = []
    for item in legs:
        row = object_value(item)
        parsed.append(LegRequest(identifier(row.get('site'), 'site'),
                                 identifier(row.get('show'), 'show'),
                                 integer(row.get('opening_beat'), 'opening_beat'),
                                 parse_openings(row.get('openings'))))
    if len({leg.site for leg in parsed}) != 2:
        raise APIError(409, 'a simulcast uses two different sites')
    if len({leg.show for leg in parsed}) != 2:
        raise APIError(409, 'a simulcast uses two different shows')
    policy = payload.get('policy')
    if policy is not None and policy not in ('by_openings', 'at_desk'):
        raise APIError(422, 'policy must be by_openings or at_desk')
    return request, tuple(parsed), policy
