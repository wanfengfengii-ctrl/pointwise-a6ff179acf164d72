import argparse

from close.issue import finish_show, init_closeout_schema
from close.lookup import read_closeout
from dispatch.simulcast import route_dispatch, target_url
from dispatch.status import init_dispatch_schema
from program.release import handle_program_request, init_program_schema, read_released_show
from radio_http import (APIError, JSONHandler, ServiceServer, identifier, open_database,
                        parse_site_map)
from simulcast.desk import post_closeout, post_decision, tail_basis
from simulcast.desk import read_closeout as read_simulcast_closeout
from simulcast.registration import (init_simulcast_schema, read_leg_config, read_show_config,
                                    read_simulcast, register_simulcast, simulcast_for_show)
from sources.catalog import init_source_schema
from sources.intake import submit_source


class DirectorHandler(JSONHandler):
    def route(self, db, method, parts, payload):
        if method == 'POST':
            return self._post(db, parts, payload)
        if method == 'GET':
            return self._get(db, parts)
        raise APIError(404, 'route not found')

    def _post(self, db, parts, payload):
        if parts == ('sources',):
            return 200, submit_source(db, payload)
        if parts == ('programs',):
            return 200, handle_program_request(db, payload)
        if parts == ('dispatches',):
            return route_dispatch(self.server, db, payload)
        if parts == ('simulcasts',):
            return 200, register_simulcast(self.server, db, payload)
        if parts == ('closeouts',):
            show = identifier(payload.get('show'), 'show')
            if simulcast_for_show(db, show) is not None:
                raise APIError(409, 'simulcast shows are signed on the simulcast route')
            return finish_show(db, target_url(self.server, db, show), show)
        if len(parts) == 3 and parts[0] == 'simulcasts' and parts[2] == 'closeout':
            return post_closeout(self.server, db, identifier(parts[1], 'simulcast'), payload)
        if len(parts) == 3 and parts[0] == 'simulcasts' and parts[2] == 'decision':
            return post_decision(self.server, db, identifier(parts[1], 'simulcast'), payload)
        raise APIError(404, 'route not found')

    def _get(self, db, parts):
        if len(parts) == 2 and parts[0] == 'closeouts':
            saved = read_closeout(db, identifier(parts[1], 'show'))
            if saved is None:
                raise APIError(404, 'fixed closeout not found')
            return 200, saved
        if len(parts) == 2 and parts[0] == 'simulcasts':
            record = read_simulcast(db, identifier(parts[1], 'simulcast'))
            if record is None:
                raise APIError(404, 'simulcast not found')
            return 200, record.as_payload()
        if len(parts) == 3 and parts[0] == 'simulcasts' and parts[2] == 'closeout':
            saved = read_simulcast_closeout(db, identifier(parts[1], 'simulcast'))
            if saved is None:
                raise APIError(404, 'fixed simulcast closeout not found')
            return 200, saved
        if len(parts) == 5 and parts[:3] == ('internal', 'simulcasts', 'leg'):
            return 200, read_leg_config(db, identifier(parts[3], 'simulcast'),
                                        identifier(parts[4], 'site'))
        if len(parts) == 5 and parts[:3] == ('internal', 'simulcasts', 'basis'):
            return tail_basis(self.server, db, identifier(parts[3], 'simulcast'),
                              identifier(parts[4], 'site'))
        if len(parts) == 4 and parts[:2] == ('internal', 'simulcasts') and parts[2] == 'show':
            return 200, read_show_config(db, identifier(parts[3], 'show'))
        if len(parts) == 3 and parts[:2] == ('internal', 'shows'):
            released = read_released_show(db, identifier(parts[2], 'show'))
            if released is None:
                raise APIError(404, 'released program not found')
            window = released.schedule.window
            return 200, {'show': released.show, 'start': window.start, 'end': window.end}
        raise APIError(404, 'route not found')

    def _site(self):
        site = self.headers.get('X-Radio-Site')
        if site is None:
            raise APIError(422, 'site header is required')
        return identifier(site, 'site')


def build_director_server(database, peer=None, port=0, air_sites=None, policy=None):
    with open_database(database) as db, db:
        init_source_schema(db)
        init_program_schema(db)
        init_dispatch_schema(db)
        init_closeout_schema(db)
        init_simulcast_schema(db)
    server = ServiceServer(port, DirectorHandler, database, peer, air_sites)
    server.simulcast_policy = policy or 'at_desk'
    return server


def main():
    parser = argparse.ArgumentParser(description='Run the community radio director service')
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--peer', help='URL of the local air service')
    parser.add_argument('--air-site', action='append', default=[],
                        help='name=url of a broadcast site')
    parser.add_argument('--policy', choices=('by_openings', 'at_desk'),
                        default='at_desk', help='tail policy for simulcasts')
    args = parser.parse_args()
    air_sites = parse_site_map(args.air_site)
    peer = args.peer or (next(iter(air_sites.values())) if air_sites else None)
    if peer is None:
        parser.error('provide --peer or at least one --air-site')
    with build_director_server(args.db, peer, args.port, air_sites, args.policy) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
