from dispatch.commands import build_command
from dispatch.retry import send_original_command
from dispatch.status import DispatchStore
from program.release import read_released_show
from radio_http import APIError, identifier, integer


def dispatch_frame(db, air_url, payload):
    show = identifier(payload.get('show'), 'show')
    request = identifier(payload.get('request'), 'request')
    beat = integer(payload.get('beat'), 'beat')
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
        result = send_original_command(air_url, record.command)
        if result.accepted:
            record = store.mark_accepted(result.command)
        else:
            # Another retry may have received the confirmation while this one lost it.
            record = store.get(show, request)
    return (200 if record.accepted else 202), record.as_payload()
