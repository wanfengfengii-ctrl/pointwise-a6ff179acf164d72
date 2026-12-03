import argparse

from close.issue import finish_show, init_closeout_schema
from close.lookup import read_closeout
from dispatch.delivery import dispatch_frame
from dispatch.status import init_dispatch_schema
from program.release import handle_program_request, init_program_schema, read_released_show
from radio_http import APIError, JSONHandler, ServiceServer, identifier, open_database
from sources.catalog import init_source_schema
from sources.intake import submit_source


class DirectorHandler(JSONHandler):
    def route(self, db, method, parts, payload):
        if method == 'POST':
            if parts == ('sources',):
                return 200, submit_source(db, payload)
            if parts == ('programs',):
                return 200, handle_program_request(db, payload)
            if parts == ('dispatches',):
                return dispatch_frame(db, self.server.peer, payload)
            if parts == ('closeouts',):
                return finish_show(db, self.server.peer, identifier(payload.get('show'), 'show'))
        if method == 'GET':
            if len(parts) == 2 and parts[0] == 'closeouts':
                saved = read_closeout(db, identifier(parts[1], 'show'))
                if saved is None:
                    raise APIError(404, 'fixed closeout not found')
                return 200, saved
            if len(parts) == 3 and parts[:2] == ('internal', 'shows'):
                released = read_released_show(db, identifier(parts[2], 'show'))
                if released is None:
                    raise APIError(404, 'released program not found')
                window = released.schedule.window
                return 200, {'show': released.show, 'start': window.start, 'end': window.end}
        raise APIError(404, 'route not found')


def build_director_server(database, peer, port=0):
    with open_database(database) as db, db:
        init_source_schema(db)
        init_program_schema(db)
        init_dispatch_schema(db)
        init_closeout_schema(db)
    return ServiceServer(port, DirectorHandler, database, peer)


def main():
    parser = argparse.ArgumentParser(description='Run the community radio director service')
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--peer', required=True, help='URL of the local air service')
    args = parser.parse_args()
    with build_director_server(args.db, args.peer, args.port) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
