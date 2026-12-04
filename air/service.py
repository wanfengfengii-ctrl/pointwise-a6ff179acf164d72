import argparse

from air.clock import air_frame
from air.inbox import accept_dispatch, init_inbox_schema
from air.output import init_output_schema
from air.receipts import init_receipt_schema, list_show_receipts, read_receipt
from air.shows import init_air_show_schema, read_air_show
from air.simulcast import (ensure_membership, init_simulcast_air_schema, play_simulcast_beat,
                           protected_beat, public_simulcast, read_air_simulcast,
                           simulcast_air_route)
from dispatch.commands import DispatchCommand
from radio_http import (APIError, JSONHandler, PeerUnavailable, ServiceServer, identifier,
                        integer, open_database, request_json)


def fetch_show_window(director_url, show):
    status, payload = request_json(director_url, f'/internal/shows/{show}')
    if status == 404:
        raise APIError(404, 'released program not found')
    if status != 200 or payload.get('show') != show:
        raise PeerUnavailable('released window could not be verified')
    try:
        start = integer(payload.get('start'), 'start')
        end = integer(payload.get('end'), 'end')
    except APIError as exc:
        raise PeerUnavailable('invalid released window') from exc
    if start > end:
        raise PeerUnavailable('invalid released window')
    return start, end


class AirHandler(JSONHandler):
    def route(self, db, method, parts, payload):
        if method == 'GET' and len(parts) == 2 and parts[0] == 'simulcasts':
            return public_simulcast(db, self.server, parts[1])

        if len(parts) == 3 and parts[0] == 'simulcasts':
            return simulcast_air_route(db, self.server, method, parts[1], parts[2], payload)

        if method == 'POST' and parts == ('air',):
            show = identifier(payload.get('show'), 'show')
            request = identifier(payload.get('request'), 'request')
            beat = integer(payload.get('beat'), 'beat')
            opening = payload.get('opening')
            if opening is not None:
                opening = identifier(opening, 'opening')
            record = read_air_simulcast(db, show)
            if record is None:
                record = ensure_membership(db, self.server, show)
            if record is not None and protected_beat(record, beat):
                return play_simulcast_beat(db, record, request, beat, opening)
            if record is not None and opening is not None:
                raise APIError(409, 'only the opening beat takes an opening id')
            if opening is not None:
                raise APIError(409, 'opening does not belong to this site or show')
            window = None
            if read_air_show(db, show) is None:
                try:
                    window = fetch_show_window(self.server.peer, show)
                except PeerUnavailable:
                    # The transaction below rechecks for a concurrently admitted command.
                    pass
            return air_frame(db, show, request, beat, window)
        if method == 'POST' and parts == ('internal', 'inbox'):
            command = DispatchCommand.from_payload(payload)
            return 200, accept_dispatch(db, command).as_payload()
        if method == 'GET' and len(parts) == 3:
            if parts[0] == 'receipts':
                receipt = read_receipt(db, identifier(parts[1], 'show'),
                                       identifier(parts[2], 'request'))
                if receipt is None:
                    raise APIError(404, 'air receipt not found')
                return 200, receipt.as_payload()
            if parts[:2] == ('internal', 'receipts'):
                show = identifier(parts[2], 'show')
                receipts = list_show_receipts(db, show)
                return 200, {'show': show, 'receipts': [row.as_payload() for row in receipts]}
        raise APIError(404, 'route not found')


def build_air_server(database, peer, port=0, site=None):
    with open_database(database) as db, db:
        init_air_show_schema(db)
        init_inbox_schema(db)
        init_output_schema(db)
        init_receipt_schema(db)
        init_simulcast_air_schema(db)
    server = ServiceServer(port, AirHandler, database, peer)
    server.site = site
    return server


def main():
    parser = argparse.ArgumentParser(description='Run the community radio air service')
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--peer', required=True, help='URL of the local director service')
    parser.add_argument('--site', help='name of this broadcast site')
    args = parser.parse_args()
    with build_air_server(args.db, args.peer, args.port, args.site) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
