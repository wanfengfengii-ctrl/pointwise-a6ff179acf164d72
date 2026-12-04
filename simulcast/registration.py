"""Director-side registration bookkeeping for a two-site simulcast."""
import hashlib
import json
from dataclasses import dataclass

from program.release import read_released_show
from radio_http import APIError
from simulcast.shared import frame_key, parse_registration
from sources.catalog import read_frozen_frame


@dataclass(frozen=True)
class ResolvedLeg:
    site: str
    show: str
    opening_beat: int
    tail_beat: int
    openings: tuple[dict, ...]

    def as_payload(self):
        return {'site': self.site, 'show': self.show, 'opening_beat': self.opening_beat,
                'tail_beat': self.tail_beat, 'openings': list(self.openings)}

    def option(self, opening_id):
        for option in self.openings:
            if option['id'] == opening_id:
                return option
        return None


@dataclass(frozen=True)
class SimulcastRecord:
    simulcast: str
    policy: str
    legs: tuple[ResolvedLeg, ...]
    commitments: dict

    def as_payload(self):
        return {'simulcast': self.simulcast, 'policy': self.policy}

    def leg_for(self, site):
        for leg in self.legs:
            if leg.site == site:
                return leg
        return None

    def leg_for_show(self, show):
        for leg in self.legs:
            if leg.show == show:
                return leg
        return None

    def pair_for(self, pair):
        return self.commitments.get(pair)

    def body(self):
        return {'policy': self.policy, 'legs': [leg.as_payload() for leg in self.legs]}


def init_simulcast_schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS simulcasts (
            simulcast TEXT PRIMARY KEY,
            policy TEXT NOT NULL,
            body TEXT NOT NULL,
            commitments TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS simulcast_shows (
            show TEXT PRIMARY KEY,
            simulcast TEXT NOT NULL REFERENCES simulcasts(simulcast),
            site TEXT NOT NULL,
            opening_beat INTEGER NOT NULL,
            tail_beat INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS simulcast_decisions (
            simulcast TEXT NOT NULL REFERENCES simulcasts(simulcast),
            pair TEXT NOT NULL,
            decision TEXT NOT NULL UNIQUE,
            request TEXT,
            tail TEXT NOT NULL,
            PRIMARY KEY (simulcast, pair)
        );
        CREATE TABLE IF NOT EXISTS simulcast_active (
            simulcast TEXT PRIMARY KEY REFERENCES simulcasts(simulcast),
            pair TEXT NOT NULL,
            decision TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS simulcast_closeouts (
            simulcast TEXT PRIMARY KEY REFERENCES simulcasts(simulcast),
            request TEXT NOT NULL,
            closeout TEXT NOT NULL
        );
    ''')


def read_simulcast(db, simulcast):
    row = db.execute('SELECT * FROM simulcasts WHERE simulcast = ?', (simulcast,)).fetchone()
    if row is None:
        return None
    body = json.loads(row['body'])
    legs = tuple(ResolvedLeg(item['site'], item['show'], item['opening_beat'],
                             item['tail_beat'], tuple(item['openings']))
                 for item in body['legs'])
    return SimulcastRecord(row['simulcast'], row['policy'], legs,
                           json.loads(row['commitments']))


def simulcast_for_show(db, show):
    return db.execute('SELECT * FROM simulcast_shows WHERE show = ?', (show,)).fetchone()


def read_decision(db, simulcast, pair):
    row = db.execute('SELECT * FROM simulcast_decisions WHERE simulcast = ? AND pair = ?',
                     (simulcast, pair)).fetchone()
    if row is None:
        return None
    return {'simulcast': row['simulcast'], 'pair': row['pair'], 'decision': row['decision'],
            'request': row['request'], 'tail': json.loads(row['tail'])}


def read_closeout(db, simulcast):
    row = db.execute('SELECT closeout FROM simulcast_closeouts WHERE simulcast = ?',
                     (simulcast,)).fetchone()
    return None if row is None else json.loads(row['closeout'])


def _store(db, record):
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('INSERT INTO simulcasts VALUES (?, ?, ?, ?)',
                   (record.simulcast, record.policy, json.dumps(record.body()),
                    json.dumps(record.commitments)))
        for leg in record.legs:
            db.execute('INSERT INTO simulcast_shows VALUES (?, ?, ?, ?, ?)',
                       (leg.show, record.simulcast, leg.site, leg.opening_beat, leg.tail_beat))


def _resolve_frame(db, value, field):
    source, position = frame_key(value)
    frame = read_frozen_frame(db, source, position)
    if frame is None:
        raise APIError(404, f'{field} does not reference a frozen station frame')
    row = frame.frames[0]
    return {'source': source, 'position': row.position, 'sample': row.sample}


def _resolve_leg(db, leg):
    released = read_released_show(db, leg.show)
    if released is None:
        raise APIError(404, 'released program not found')
    first = released.schedule.find(leg.opening_beat)
    second = released.schedule.find(leg.opening_beat + 1)
    if first is None or second is None or first.kind != 'station' or second.kind != 'station':
        raise APIError(422, 'opening beat must have an adjacent station beat pair')
    openings = [{'id': option.id,
                 'frame': _resolve_frame(db, option.frame, 'opening frame'),
                 'tails': [_resolve_frame(db, tail, 'tail') for tail in option.tails]}
                for option in leg.openings]
    return ResolvedLeg(leg.site, leg.show, leg.opening_beat, leg.opening_beat + 1,
                       tuple(openings))


def _targets(option):
    return {frame_key(tail) for tail in option['tails']}


def pair_key(first, second):
    if first > second:
        first, second = second, first
    return f'{first}|{second}'


def pair_options(first_option, second_option):
    return _targets(first_option) & _targets(second_option)


def _build(db, leg_requests, policy):
    legs = tuple(sorted((_resolve_leg(db, leg) for leg in leg_requests),
                        key=lambda leg: leg.site))
    commitments = {}
    for first in legs[0].openings:
        for second in legs[1].openings:
            common = pair_options(first, second)
            if not common:
                raise APIError(409, 'opening pairings share no tail')
            if policy != 'by_openings':
                continue
            pair = pair_key(first['id'], second['id'])
            commitments[pair] = _first_common(first, second, common)
    return legs, commitments


def _first_common(first, second, common):
    for candidate in first['tails']:
        if frame_key(candidate) in common:
            return candidate
    for candidate in second['tails']:
        if frame_key(candidate) in common:
            return candidate
    raise AssertionError('a shared tail must exist')


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


def register_simulcast(server, db, payload):
    request, leg_requests, requested_policy = parse_registration(payload)
    for leg in leg_requests:
        if leg.site not in server.air_sites:
            raise APIError(404, 'site is not configured on this desk')

    existing = read_simulcast(db, request)
    if existing is not None:
        if requested_policy is not None and requested_policy != existing.policy:
            raise APIError(409, 'simulcast number is already registered with a different policy')
        legs, _ = _build(db, leg_requests, existing.policy)
        candidate = {'policy': existing.policy, 'legs': [leg.as_payload() for leg in legs]}
        if _canonical(candidate) == _canonical(existing.body()):
            return existing.as_payload()
        raise APIError(409, 'simulcast number is already registered with different content')

    for leg in leg_requests:
        if simulcast_for_show(db, leg.show) is not None:
            raise APIError(409, 'program already belongs to a simulcast')
        if db.execute('SELECT 1 FROM dispatch_records WHERE show = ? LIMIT 1',
                      (leg.show,)).fetchone() is not None:
            raise APIError(409, 'program already has dispatch records')

    policy = requested_policy if requested_policy is not None else server.simulcast_policy
    legs, commitments = _build(db, leg_requests, policy)
    record = SimulcastRecord(request, policy, legs, commitments)
    _store(db, record)
    return record.as_payload()


def leg_config(db, record, leg):
    released = read_released_show(db, leg.show)
    if released is None:
        raise APIError(404, 'released program not found')
    window = released.schedule.window
    return {'simulcast': record.simulcast, 'policy': record.policy, 'site': leg.site,
            'show': leg.show, 'start': window.start, 'end': window.end,
            'opening_beat': leg.opening_beat, 'tail_beat': leg.tail_beat,
            'openings': [dict(option) for option in leg.openings]}


def read_leg_config(db, simulcast, site):
    record = read_simulcast(db, simulcast)
    if record is None:
        raise APIError(404, 'simulcast not found')
    leg = record.leg_for(site)
    if leg is None:
        raise APIError(404, 'site does not take part in this simulcast')
    return leg_config(db, record, leg)


def read_show_config(db, show):
    row = simulcast_for_show(db, show)
    if row is None:
        raise APIError(404, 'show does not belong to a simulcast')
    return read_leg_config(db, row['simulcast'], row['site'])


def next_decision_id(db, simulcast):
    count = db.execute('SELECT COUNT(*) FROM simulcast_decisions WHERE simulcast = ?',
                       (simulcast,)).fetchone()[0]
    base = f'{simulcast}-d{count + 1}'
    if len(base) > 64:
        base = f'd{count + 1}-' + hashlib.sha1(simulcast.encode()).hexdigest()[:12]
    return base
