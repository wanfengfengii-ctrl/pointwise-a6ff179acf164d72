import argparse

from air.clock import air_frame
from air.inbox import accept_dispatch, init_inbox_schema
from air.output import init_output_schema
from air.receipts import init_receipt_schema, list_show_receipts, read_receipt
from air.shows import init_air_show_schema, read_air_show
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
        if method == 'POST' and parts == ('air',):
            show = identifier(payload.get('show'), 'show')
            request = identifier(payload.get('request'), 'request')
            beat = integer(payload.get('beat'), 'beat')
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


def build_air_server(database, peer, port=0):
    with open_database(database) as db, db:
        init_air_show_schema(db)
        init_inbox_schema(db)
        init_output_schema(db)
        init_receipt_schema(db)
    return ServiceServer(port, AirHandler, database, peer)


def main():
    parser = argparse.ArgumentParser(description='Run the community radio air service')
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--peer', required=True, help='URL of the local director service')
    args = parser.parse_args()
    with build_air_server(args.db, args.peer, args.port) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
