"""Dispatch that respects simulcast membership and site routing."""
from dispatch.commands import build_command
from dispatch.retry import send_original_command
from dispatch.status import DispatchStore
from program.release import read_released_show
from radio_http import APIError, identifier, integer
from simulcast.registration import simulcast_for_show


def target_url(server, db, show):
    row = simulcast_for_show(db, show)
    if row is None:
        return server.peer
    url = server.air_sites.get(row['site'])
    if url is None:
        raise APIError(404, 'site is not configured on this desk')
    return url


def route_dispatch(server, db, payload):
    show = identifier(payload.get('show'), 'show')
    request = identifier(payload.get('request'), 'request')
    beat = integer(payload.get('beat'), 'beat')

    membership = simulcast_for_show(db, show)
    if membership is not None and beat in (membership['opening_beat'],
                                           membership['tail_beat']):
        raise APIError(409, 'this beat is protected by a simulcast')

    store = DispatchStore(db)
    record = store.get(show, request)
    if record is None:
        released = read_released_show(db, show)
        if released is None:
            raise APIError(404, 'released program not found')
        record = store.bind(build_command(released, request, beat))
    elif record.command.frame.beat != beat:
        raise APIError(409, 'dispatch number already binds a different beat')

    if not record.accepted:
        result = send_original_command(target_url(server, db, show), record.command)
        if result.accepted:
            record = store.mark_accepted(result.command)
        else:
            # Another retry may have received the confirmation while this one lost it.
            record = store.get(show, request)
    return (200 if record.accepted else 202), record.as_payload()
