"""Desk-side evidence, decisions, tail basis and the joint closeout."""
import json

from air.receipts import AirReceipt
from program.release import read_released_show
from program.schedule import ScheduledBeat
from radio_http import (APIError, PeerUnavailable, identifier, integer, object_value,
                        request_json)
from simulcast.registration import (next_decision_id, pair_key, pair_options, read_decision,
                                    read_simulcast)


def _site_url(server, site):
    url = server.air_sites.get(site)
    if url is None:
        raise APIError(404, 'site is not configured on this desk')
    return url


def collect_leg_receipts(server, leg):
    """Verified receipt snapshot for a leg; None when the site cannot be read."""
    try:
        status, payload = request_json(_site_url(server, leg.site),
                                       f'/internal/receipts/{leg.show}')
    except PeerUnavailable:
        return None
    if status != 200 or not isinstance(payload, dict) or payload.get('show') != leg.show:
        return None
    rows = payload.get('receipts')
    if not isinstance(rows, list):
        return None
    try:
        return tuple(AirReceipt.from_payload(row) for row in rows)
    except APIError:
        return None


def frame_matches(frame, value):
    return (frame.kind == 'station' and frame.source == value['source']
            and frame.position == value['position'] and frame.sample == value['sample'])


def match_opening(record, leg, receipts):
    if receipts is None:
        return None
    for receipt in dict.fromkeys(receipts):
        if (receipt.show == leg.show and receipt.frame.beat == leg.opening_beat
                and receipt.simulcast == record.simulcast and receipt.opening is not None
                and receipt.decision is None):
            option = leg.option(receipt.opening)
            if option is not None and frame_matches(receipt.frame, option['frame']):
                return receipt
    return None


def actual_pair(server, record):
    """The verified opening pair currently read from both sites, or None."""
    receipts = []
    for leg in record.legs:
        receipt = match_opening(record, leg, collect_leg_receipts(server, leg))
        if receipt is None:
            return None
        receipts.append(receipt)
    return ((receipts[0].opening, receipts[1].opening),
            pair_key(receipts[0].opening, receipts[1].opening))


def _save_decision(db, record, pair, request, tail):
    decision_id = next_decision_id(db, record.simulcast)
    with db:
        db.execute('BEGIN IMMEDIATE')
        prior = read_decision(db, record.simulcast, pair)
        if prior is not None:
            return prior
        db.execute('INSERT INTO simulcast_decisions VALUES (?, ?, ?, ?, ?)',
                   (record.simulcast, pair, decision_id, request, json.dumps(tail)))
        db.execute('INSERT INTO simulcast_active VALUES (?, ?, ?) ON CONFLICT (simulcast) '
                   'DO NOTHING', (record.simulcast, pair, decision_id))
    return read_decision(db, record.simulcast, pair)


def active_decision(db, simulcast):
    """The single fixed decision for this simulcast, if any."""
    row = db.execute('SELECT pair, decision FROM simulcast_active WHERE simulcast = ?',
                     (simulcast,)).fetchone()
    if row is None:
        return None
    return read_decision(db, simulcast, row['pair'])


def fixed_decision(server, db, record):
    """Create or return the decision for whatever opening pair is actually verifiable."""
    pair_info = actual_pair(server, record)
    if pair_info is not None:
        ids, pair = pair_info
        existing = read_decision(db, record.simulcast, pair)
        if existing is not None:
            return existing, None
        if record.policy == 'by_openings':
            tail = record.pair_for(pair)
            if tail is not None:
                return _save_decision(db, record, pair, '', tail), None
        return None, 'the desk has not made a formal decision'
    return None, 'opening receipts are not yet readable'


def tail_basis(server, db, simulcast, site):
    record = read_simulcast(db, simulcast)
    if record is None:
        raise APIError(404, 'simulcast not found')
    leg = record.leg_for(site)
    if leg is None:
        raise APIError(404, 'site does not take part in this simulcast')
    decision, reason = fixed_decision(server, db, record)
    if decision is None:
        decision = active_decision(db, simulcast)
        if decision is None:
            raise APIError(404, reason)
    return 200, {'simulcast': record.simulcast, 'site': site,
                 'decision': decision['decision'], 'tail': decision['tail']}


def common_tails(record, ids):
    first_id, second_id = ids
    first_option = record.legs[0].option(first_id)
    second_option = record.legs[1].option(second_id)
    if first_option is None or second_option is None:
        return None
    common = pair_options(first_option, second_option)
    if not common:
        return None
    ordered = []
    for option in (first_option, second_option):
        for tail in option['tails']:
            key = (tail['source'], tail['position'])
            if key in common and not any((t['source'], t['position']) == key for t in ordered):
                ordered.append(tail)
    return ordered


def post_decision(server, db, simulcast, payload):
    record = read_simulcast(db, simulcast)
    if record is None:
        raise APIError(404, 'simulcast not found')
    request = identifier(payload.get('request'), 'request')
    tail = object_value(payload.get('tail'))
    chosen = {'source': identifier(tail.get('source'), 'tail source'),
              'position': integer(tail.get('position'), 'tail position')}

    pair_info = actual_pair(server, record)
    if pair_info is None:
        return 202, {'simulcast': record.simulcast, 'status': 'pending'}
    ids, pair = pair_info
    existing = read_decision(db, record.simulcast, pair)
    if existing is not None:
        if ((existing['tail']['source'], existing['tail']['position'])
                == (chosen['source'], chosen['position'])):
            return 200, {'decision': existing['decision'], 'tail': existing['tail']}
        raise APIError(409, 'the decision is already fixed for the played openings')

    if record.policy == 'by_openings':
        fixed = record.pair_for(pair)
        if fixed is None:
            raise APIError(409, 'the played openings share no fixed tail')
        saved = _save_decision(db, record, pair, request, fixed)
        return 200, {'decision': saved['decision'], 'tail': saved['tail']}

    active = active_decision(db, record.simulcast)
    if active is not None:
        raise APIError(409, 'the decision is already fixed for the played openings')

    options = common_tails(record, ids)
    if options is None:
        raise APIError(409, 'the played openings are not registered together')
    match = next((option for option in options
                  if (option['source'], option['position'])
                  == (chosen['source'], chosen['position'])), None)
    if match is None:
        raise APIError(409, 'tail is not common to the played openings')
    saved = _save_decision(db, record, pair, request, match)
    return 200, {'decision': saved['decision'], 'tail': saved['tail']}


def _match_scheduled(scheduled, receipts):
    """One genuine receipt for every scheduled beat, otherwise beats are missing."""
    observed = tuple(dict.fromkeys(receipts))
    by_beat = {}
    for receipt in observed:
        by_beat.setdefault(receipt.frame.beat, []).append(receipt)
    matched = []
    missing = []
    for beat in scheduled:
        rows = [row for row in by_beat.get(beat.beat, ()) if row.frame == beat]
        if len(rows) == 1 and observed.count(rows[0]) == 1:
            matched.append(rows[0])
        else:
            missing.append(beat.beat)
    if missing:
        return None, tuple(missing)
    ids = {row.receipt for row in matched}
    requests = {row.request for row in matched}
    if len(ids) != len(matched) or len(requests) != len(matched):
        return None, tuple(beat.beat for beat in scheduled)
    return tuple(matched), ()


def _expected_beats(record, leg, released, decision, opening_receipt):
    option = leg.option(opening_receipt.opening)
    rows = []
    for beat in released.schedule.beats:
        if beat.beat == leg.opening_beat:
            rows.append(ScheduledBeat(beat.beat, 'station', option['frame']['source'],
                                      option['frame']['position'],
                                      option['frame']['sample']))
        elif beat.beat == leg.tail_beat:
            rows.append(ScheduledBeat(beat.beat, 'station', decision['tail']['source'],
                                      decision['tail']['position'],
                                      decision['tail']['sample']))
        else:
            rows.append(beat)
    return tuple(rows)


def _leg_closeout(server, db, record, leg, decision, pair_ids):
    released = read_released_show(db, leg.show)
    if released is None:
        raise APIError(404, 'released program not found')
    receipts = collect_leg_receipts(server, leg)
    if receipts is None:
        return None, None, 'the site receipts are not readable'
    opening = match_opening(record, leg, receipts)
    if opening is None:
        return None, (leg.opening_beat,), 'the opening receipt is missing'
    tail = None
    for receipt in dict.fromkeys(receipts):
        if (receipt.show == leg.show and receipt.frame.beat == leg.tail_beat
                and receipt.simulcast == record.simulcast
                and receipt.decision == decision['decision']
                and receipt.opening is None
                and frame_matches(receipt.frame, decision['tail'])):
            tail = receipt
            break
    if tail is None:
        return None, (leg.tail_beat,), 'the tail receipt is missing'

    expected = _expected_beats(record, leg, released, decision, opening)
    matched, missing = _match_scheduled(expected, receipts)
    if matched is None:
        return None, missing, 'the program is not completely played'
    return {'site': leg.site, 'show': leg.show,
            'opening_beat': leg.opening_beat, 'tail_beat': leg.tail_beat,
            'opening_receipt': opening.as_payload(),
            'tail_receipt': tail.as_payload()}, None, None


def post_closeout(server, db, simulcast, payload):
    request = identifier(payload.get('request'), 'request')
    record = read_simulcast(db, simulcast)
    if record is None:
        raise APIError(404, 'simulcast not found')
    saved = read_closeout_row(db, simulcast)
    if saved is not None:
        if saved['request'] == request:
            return 200, saved['closeout']
        raise APIError(409, 'simulcast closeout number already binds a different request')

    pending = {'simulcast': simulcast, 'status': 'pending', 'missing': None}
    pair_info = actual_pair(server, record)
    if pair_info is None:
        return 202, pending
    ids, pair = pair_info
    decision = read_decision(db, record.simulcast, pair)
    if decision is None:
        return 202, pending

    missing = []
    legs = []
    for leg in record.legs:
        line, beats, reason = _leg_closeout(server, db, record, leg, decision, ids)
        if line is None:
            if beats:
                missing.extend(beats)
            else:
                pending['missing'] = None
                return 202, pending
            continue
        legs.append(line)
    if missing:
        pending['missing'] = sorted(set(missing))
        return 202, pending

    summary = {'simulcast': record.simulcast, 'status': 'closed',
               'decision': decision['decision'], 'tail': decision['tail'],
               'legs': legs}
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = read_closeout_row(db, simulcast)
        if row is not None:
            if row['request'] != request:
                raise APIError(409, 'simulcast closeout number already binds a different request')
            return 200, row['closeout']
        db.execute('INSERT INTO simulcast_closeouts VALUES (?, ?, ?)',
                   (simulcast, request, json.dumps(summary)))
    return 200, read_closeout(db, simulcast)


def read_closeout_row(db, simulcast):
    row = db.execute('SELECT request, closeout FROM simulcast_closeouts '
                     'WHERE simulcast = ?', (simulcast,)).fetchone()
    if row is None:
        return None
    return {'request': row['request'], 'closeout': json.loads(row['closeout'])}


def read_closeout(db, simulcast):
    row = read_closeout_row(db, simulcast)
    return None if row is None else row['closeout']
