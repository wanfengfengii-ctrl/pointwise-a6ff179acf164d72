"""Broadcast-site state for the two protected beats of a simulcast."""
import json
from dataclasses import dataclass

from air.inbox import mark_played
from air.output import append_output
from air.receipts import bind_air_request, get_air_request, read_receipt, record_receipt
from air.shows import advance_beat, read_air_show, remember_show
from dispatch.commands import DispatchCommand
from program.schedule import ScheduledBeat
from radio_http import (APIError, PeerUnavailable, identifier, integer, object_value,
                        request_json)


@dataclass(frozen=True)
class AirSimulcast:
    show: str
    simulcast: str
    site: str
    policy: str
    start: int
    end: int
    opening_beat: int
    tail_beat: int
    openings: tuple[dict, ...]
    installed: bool
    install_request: str | None
    decision: str | None
    tail: dict | None
    prepare_request: str | None

    def option(self, opening_id):
        for option in self.openings:
            if option['id'] == opening_id:
                return option
        return None


def init_simulcast_air_schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS air_simulcasts (
            show TEXT PRIMARY KEY,
            simulcast TEXT NOT NULL,
            site TEXT NOT NULL,
            policy TEXT NOT NULL,
            start INTEGER NOT NULL,
            end INTEGER NOT NULL,
            opening_beat INTEGER NOT NULL,
            tail_beat INTEGER NOT NULL,
            openings TEXT NOT NULL,
            installed INTEGER NOT NULL DEFAULT 0 CHECK (installed IN (0, 1)),
            install_request TEXT,
            decision TEXT,
            tail TEXT,
            prepare_request TEXT,
            UNIQUE (simulcast, site)
        );
        CREATE TABLE IF NOT EXISTS air_pending_openings (
            show TEXT NOT NULL,
            request TEXT NOT NULL,
            opening TEXT NOT NULL,
            PRIMARY KEY (show, request),
            FOREIGN KEY (show, request) REFERENCES air_requests(show, request)
        );
    ''')


def read_air_simulcast(db, show):
    row = db.execute('SELECT * FROM air_simulcasts WHERE show = ?', (show,)).fetchone()
    if row is None:
        return None
    return AirSimulcast(row['show'], row['simulcast'], row['site'], row['policy'],
                        row['start'], row['end'], row['opening_beat'], row['tail_beat'],
                        tuple(json.loads(row['openings'])), bool(row['installed']),
                        row['install_request'], row['decision'],
                        None if row['tail'] is None else json.loads(row['tail']),
                        row['prepare_request'])


def read_air_simulcast_for(db, simulcast, site):
    row = db.execute('SELECT show FROM air_simulcasts WHERE simulcast = ? AND site = ?',
                     (simulcast, site)).fetchone()
    return None if row is None else read_air_simulcast(db, row['show'])


def simulcast_show(db, show):
    return read_air_simulcast(db, show)


def _frame(beat, value, sample=None):
    return ScheduledBeat(beat, 'station', value['source'], value['position'],
                         value['sample'] if sample is None else sample)


def _ensure_slot(db, command):
    existing = db.execute('SELECT command FROM inbox_slots WHERE show = ? AND beat = ?',
                          (command.show, command.frame.beat)).fetchone()
    if existing is not None:
        earlier = DispatchCommand.from_payload(json.loads(existing['command']))
        if earlier.frame != command.frame:
            raise APIError(409, 'beat is already bound to different content')
        return
    db.execute('INSERT INTO inbox_slots (show, beat, command) VALUES (?, ?, ?)',
               (command.show, command.frame.beat, json.dumps(command.as_payload())))


def play_frame(db, record, request, beat, frame, opening=None, decision=None):
    """Walk one protected beat from local material; returns (status, payload)."""
    with db:
        db.execute('BEGIN IMMEDIATE')
        waiting = {'show': record.show, 'request': request, 'beat': beat,
                   'status': 'waiting'}
        bound_beat = get_air_request(db, record.show, request)
        if bound_beat is not None:
            if beat != bound_beat:
                raise APIError(409, 'air request number already binds a different beat')
            original = read_receipt(db, record.show, request)
            if original is not None:
                return 200, original.as_payload()

        state = read_air_show(db, record.show)
        if state is None:
            state = remember_show(db, record.show, record.start, record.end)
        if state.current is None:
            raise APIError(409, 'program has already finished')
        if beat != state.current:
            raise APIError(409, 'requested beat is not the current beat')
        if bound_beat is None:
            bind_air_request(db, record.show, request, beat)

        command = DispatchCommand(record.show, 'simulcast-local', record.start, record.end,
                                  frame)
        _ensure_slot(db, command)
        event = append_output(db, command)
        receipt = record_receipt(db, event, request, simulcast=record.simulcast,
                                 opening=opening, decision=decision)
        mark_played(db, record.show, beat)
        advance_beat(db, state)
        return 200, receipt.as_payload()


def _hold(db, record, request, beat, opening=None):
    """Bind the request number to this beat while material is still pending."""
    with db:
        db.execute('BEGIN IMMEDIATE')
        bound_beat = get_air_request(db, record.show, request)
        if bound_beat is not None and bound_beat != beat:
            raise APIError(409, 'air request number already binds a different beat')
        if read_receipt(db, record.show, request) is not None:
            raise APIError(409, 'air request number already has a receipt')
        state = read_air_show(db, record.show)
        if state is None:
            state = remember_show(db, record.show, record.start, record.end)
        if state.current is None or state.current != beat:
            raise APIError(409, 'requested beat is not the current beat')
        if bound_beat is None:
            bind_air_request(db, record.show, request, beat)
            if opening is not None:
                db.execute('INSERT INTO air_pending_openings VALUES (?, ?, ?)',
                           (record.show, request, opening))
    return 202, {'show': record.show, 'request': request, 'beat': beat, 'status': 'waiting'}


def _held_opening(db, show, request):
    row = db.execute('SELECT opening FROM air_pending_openings WHERE show = ? AND request = ?',
                     (show, request)).fetchone()
    return None if row is None else row['opening']


def play_simulcast_beat(db, record, request, beat, opening_id):
    """Handle /air when the beat is protected; None means an ordinary beat."""
    if beat == record.opening_beat:
        if opening_id is None:
            raise APIError(409, 'the opening beat requires an opening id')
        option = record.option(opening_id)
        if option is None:
            raise APIError(409, 'opening id does not belong to this simulcast')
        if not record.installed:
            stored = _held_opening(db, record.show, request)
            if stored is not None and stored != opening_id:
                raise APIError(409, 'opening request number already binds a different choice')
            return _hold(db, record, request, beat, opening=opening_id)
        return play_frame(db, record, request, beat, _frame(beat, option['frame']),
                          opening=opening_id)
    if beat == record.tail_beat:
        if opening_id is not None:
            raise APIError(409, 'the tail beat does not take an opening id')
        if record.decision is None or record.tail is None:
            return _hold(db, record, request, beat)
        return play_frame(db, record, request, beat, _frame(beat, record.tail),
                          decision=record.decision)
    if opening_id is not None:
        raise APIError(409, 'only the opening beat takes an opening id')
    return None


def protected_beat(record, beat):
    return beat in (record.opening_beat, record.tail_beat)


def _fetch_config(server, simulcast, site):
    try:
        status, payload = request_json(
            server.peer, f'/internal/simulcasts/leg/{simulcast}/{site}')
    except PeerUnavailable:
        return None
    if status == 200 and isinstance(payload, dict):
        return payload
    if status == 404:
        raise APIError(404, 'simulcast leg is not known to the desk')
    return None


def _config_from(row, simulcast, site):
    if row.get('simulcast') != simulcast or row.get('site') != site:
        raise APIError(409, 'desk returned material for a different simulcast leg')
    policy = row.get('policy')
    if policy not in ('by_openings', 'at_desk'):
        raise APIError(409, 'desk returned an invalid policy')
    values = {}
    for field in ('start', 'end', 'opening_beat', 'tail_beat'):
        values[field] = integer(row.get(field), field)
    if not values['start'] <= values['opening_beat'] <= values['tail_beat'] <= values['end']:
        raise APIError(409, 'desk returned invalid beats for the leg')
    openings = row.get('openings')
    if not isinstance(openings, list) or not openings:
        raise APIError(409, 'desk returned no opening options')
    parsed = []
    for option in openings:
        item = object_value(option)
        frame = object_value(item.get('frame'))
        parsed.append({'id': identifier(item.get('id'), 'opening id'),
                       'frame': {'source': identifier(frame.get('source'), 'source'),
                                 'position': integer(frame.get('position'), 'position'),
                                 'sample': integer(frame.get('sample'), 'sample')},
                       'tails': [_config_tail(tail) for tail in _tail_list(item)]})
    return {'show': identifier(row.get('show'), 'show'), 'policy': policy,
            **values, 'openings': parsed}


def _tail_list(item):
    tails = item.get('tails')
    if not isinstance(tails, list):
        raise APIError(409, 'desk returned an invalid tail list')
    return tails


def _config_tail(value):
    row = object_value(value)
    return {'source': identifier(row.get('source'), 'source'),
            'position': integer(row.get('position'), 'position'),
            'sample': integer(row.get('sample'), 'sample')}


def _fetch_show_config(server, show):
    try:
        status, payload = request_json(server.peer, f'/internal/simulcasts/show/{show}')
    except PeerUnavailable:
        return None
    if status == 200 and isinstance(payload, dict):
        return payload
    return None


def ensure_membership(db, server, show):
    """Remember that a show belongs to a simulcast, even before it is installed."""
    record = read_air_simulcast(db, show)
    if record is not None:
        return record
    config = _fetch_show_config(server, show)
    if config is None or server.site is None:
        return None
    simulcast = identifier(config.get('simulcast'), 'simulcast')
    if identifier(config.get('site'), 'site') != server.site:
        return None
    leg = _config_from(config, simulcast, server.site)
    if leg['show'] != show:
        return None
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''
            INSERT INTO air_simulcasts (show, simulcast, site, policy, start, end,
                opening_beat, tail_beat, openings, installed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            ON CONFLICT (show) DO NOTHING
        ''', (leg['show'], simulcast, server.site, leg['policy'], leg['start'], leg['end'],
              leg['opening_beat'], leg['tail_beat'], json.dumps(leg['openings'])))
    return read_air_simulcast(db, show)


def install_site(db, server, simulcast, request):
    site = server.site
    if site is None:
        raise APIError(404, 'this broadcast site has no simulcast name')
    record = read_air_simulcast_for(db, simulcast, site)
    if record is not None and record.installed:
        return 200, {'simulcast': simulcast, 'site': site, 'policy': record.policy,
                     'status': 'installed'}
    config = _fetch_config(server, simulcast, site)
    if config is None:
        return 202, {'simulcast': simulcast, 'site': site, 'status': 'pending'}
    leg = _config_from(config, simulcast, site)
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''
            INSERT INTO air_simulcasts (show, simulcast, site, policy, start, end,
                opening_beat, tail_beat, openings, installed, install_request)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT (show) DO UPDATE SET
                installed = 1, install_request = excluded.install_request
        ''', (leg['show'], simulcast, site, leg['policy'], leg['start'], leg['end'],
              leg['opening_beat'], leg['tail_beat'], json.dumps(leg['openings']),
              request))
    return 200, {'simulcast': simulcast, 'site': site, 'policy': leg['policy'],
                 'status': 'installed'}


def _store_basis(db, record, request, decision, tail):
    with db:
        db.execute('BEGIN IMMEDIATE')
        if record.decision is not None:
            return read_air_simulcast(db, record.show)
        db.execute('UPDATE air_simulcasts SET decision = ?, tail = ?, prepare_request = ? '
                   'WHERE show = ?',
                   (decision, json.dumps(tail), request, record.show))
    return read_air_simulcast(db, record.show)


def prepare_tail(db, server, simulcast, request):
    site = server.site
    if site is None:
        raise APIError(404, 'this broadcast site has no simulcast name')
    record = read_air_simulcast_for(db, simulcast, site)
    if record is None or not record.installed:
        raise APIError(404, 'simulcast is not installed at this site')
    if record.decision is not None and record.tail is not None:
        return 200, basis_payload(record)
    try:
        status, payload = request_json(
            server.peer, f'/internal/simulcasts/basis/{simulcast}/{site}')
    except PeerUnavailable:
        return 202, {'simulcast': simulcast, 'site': site, 'status': 'pending'}
    if status != 200 or not isinstance(payload, dict):
        return 202, {'simulcast': simulcast, 'site': site, 'status': 'pending'}
    decision = identifier(payload.get('decision'), 'decision')
    tail = _config_tail(payload.get('tail'))
    updated = _store_basis(db, record, request, decision, tail)
    return 200, basis_payload(updated)


def basis_payload(record):
    return {'simulcast': record.simulcast, 'site': record.site,
            'decision': record.decision, 'tail': record.tail}


def simulcast_air_route(db, server, method, simulcast, action, payload):
    simulcast = identifier(simulcast, 'simulcast')
    if method == 'POST':
        request = identifier(payload.get('request'), 'request')
        if action == 'install':
            return install_site(db, server, simulcast, request)
        if action == 'prepare-tail':
            return prepare_tail(db, server, simulcast, request)
    raise APIError(404, 'route not found')


def public_simulcast(db, server, simulcast):
    simulcast = identifier(simulcast, 'simulcast')
    if server.site is None:
        raise APIError(404, 'simulcast is not known at this site')
    record = read_air_simulcast_for(db, simulcast, server.site)
    if record is None:
        raise APIError(404, 'simulcast is not known at this site')
    return 200, {'simulcast': record.simulcast, 'policy': record.policy}
