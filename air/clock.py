from air.inbox import mark_played, read_queued_beat
from air.output import append_output
from air.receipts import bind_air_request, get_air_request, read_receipt, record_receipt
from air.shows import advance_beat, read_air_show, remember_show
from radio_http import APIError


def air_frame(db, show, request, beat, window=None):
    waiting = {'show': show, 'request': request, 'beat': beat}
    with db:
        db.execute('BEGIN IMMEDIATE')
        bound_beat = get_air_request(db, show, request)
        if bound_beat is not None:
            if beat != bound_beat:
                raise APIError(409, 'air request number already binds a different beat')
            original = read_receipt(db, show, request)
            if original is not None:
                return 200, original.as_payload()

        state = read_air_show(db, show)
        if state is None:
            if window is None:
                return 202, {**waiting, 'status': 'window_pending'}
            state = remember_show(db, show, *window)
        if state.current is None:
            raise APIError(409, 'program has already finished')
        if beat != state.current:
            raise APIError(409, 'requested beat is not the current beat')
        if bound_beat is None:
            bind_air_request(db, show, request, beat)

        command = read_queued_beat(db, show, beat)
        if command is None:
            return 202, {**waiting, 'status': 'waiting'}

        event = append_output(db, command)
        receipt = record_receipt(db, event, request)
        mark_played(db, show, beat)
        advance_beat(db, state)
        return 200, receipt.as_payload()
