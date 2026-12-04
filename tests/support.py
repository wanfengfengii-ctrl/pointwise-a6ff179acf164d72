import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from unittest import TestCase

from air.output import read_output_log
from air.service import build_air_server
from program.director import build_director_server
from radio_http import PeerUnavailable, open_database, read_json_body, request_json

SITE_PAIR = (("north", "A", "A-old"), ("south", "B", "B-old"))


def fixture_registration(no_match=False, request='pair'):
    def opening(name, tails):
        return {'id': name, 'frame': {'source': name, 'position': 0},
                'tails': [{'source': tail, 'position': 7} for tail in tails]}

    return {'request': request, 'legs': [
        {'site': 'north', 'show': 'A', 'opening_beat': 21,
         'openings': [opening('A1', 'XYW'), opening('A2', 'Z')]},
        {'site': 'south', 'show': 'B', 'opening_beat': 21,
         'openings': [opening('B1', 'XWZ'), opening('B2', 'Y' if no_match else 'YZ')]},
    ]}


def fixture_tracks():
    tracks = [track('calls', 'caller', 10, [71]),
              track('A-old', 'station', 0, [11, 55]),
              track('B-old', 'station', 0, [22, 55])]
    tracks.extend(track(name, 'station', 0, [sample]) for name, sample in
                  (('A1', 11), ('A2', 12), ('B1', 21), ('B2', 22)))
    tracks.extend(track(name, 'station', 7, [55]) for name in 'XYZW')
    return tracks


class RunningServer:
    def __init__(self, server):
        self.server = server
        self.url = f'http://127.0.0.1:{server.server_address[1]}'
        self.thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


class RelayHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._forward(None)

    def do_POST(self):
        self._forward(read_json_body(self.headers, self.rfile))

    def _disconnect(self):
        self.close_connection = True
        self.connection.shutdown(socket.SHUT_WR)

    def _forward(self, payload):
        relay = self.server
        with relay.lock:
            fault = relay.faults.pop(self.path, None)
            target = relay.target
            if fault == 'hold':
                relay.held.append((self.path, payload))
        if target is None or fault == 'hold':
            self._disconnect()
            return
        try:
            status, result = request_json(target, self.path, payload)
        except PeerUnavailable:
            self._disconnect()
            return
        if fault == 'drop_reply':
            self._disconnect()
            return
        raw = json.dumps(result).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format, *args):
        return


class FaultRelay(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self):
        self.lock = Lock()
        self.faults = {}
        self.held = []
        self.target = None
        super().__init__(('127.0.0.1', 0), RelayHandler)

    def point_at(self, target):
        with self.lock:
            self.target = target

    def arm(self, path, fault):
        if fault not in ('hold', 'drop_reply'):
            raise ValueError('unknown transport fault')
        with self.lock:
            if path in self.faults:
                raise AssertionError(f'transport fault still armed for {path}')
            self.faults[path] = fault

    def release(self):
        with self.lock:
            target = self.target
            path, payload = self.held.pop(0)
        if target is None:
            raise AssertionError('no running target for held request')
        return request_json(target, path, payload)


class Bench:
    def __init__(self, folder, sites=None, policy=None):
        self.director_db = Path(folder) / 'director.sqlite'
        self.site_dbs = {name: Path(folder) / f'{name}.sqlite' for name in (sites or ())}
        self.air_db = self.site_dbs.get('north', Path(folder) / 'air.sqlite')
        self.director = None
        self.air = None
        self.stations = {}
        self.to_air = None
        self.to_director = None
        self.site_relays = {}
        self.sites = tuple(sites or ())
        self.policy = policy

    def start(self):
        self.to_air = RunningServer(FaultRelay())
        self.to_director = RunningServer(FaultRelay())
        self.start_director()
        if self.sites:
            self.start_sites()
        else:
            self.start_air()

    def start_director(self):
        if self.sites:
            for name in self.sites:
                relay = self.site_relays.get(name)
                if relay is None:
                    relay = RunningServer(FaultRelay())
                    self.site_relays[name] = relay
                    self.add_relay_cleanup(relay)
            air_sites = {name: relay.url for name, relay in self.site_relays.items()}
        else:
            air_sites = None
        self.director = RunningServer(build_director_server(
            self.director_db, self.to_air.url, air_sites=air_sites, policy=self.policy))
        self.to_director.server.point_at(self.director.url)

    def add_relay_cleanup(self, relay):
        self._extra_relays = getattr(self, '_extra_relays', [])
        self._extra_relays.append(relay)

    def start_sites(self):
        for name, relay in self.site_relays.items():
            self.stations[name] = RunningServer(build_air_server(
                self.site_dbs[name], self.to_director.url, site=name))
            relay.server.point_at(self.stations[name].url)
        self.air = self.stations['north']
        # Unregistered shows still dispatch through the desk's default peer.
        self.to_air.server.point_at(self.stations['north'].url)
    def start_air(self):
        self.air = RunningServer(build_air_server(self.air_db, self.to_director.url))
        self.to_air.server.point_at(self.air.url)

    def stop_director(self):
        if self.director is not None:
            self.to_director.server.point_at(None)
            self.director.close()
            self.director = None

    def stop_air(self):
        if self.air is not None:
            self.to_air.server.point_at(None)
            self.air.close()
            self.air = None

    def stop_site(self, name):
        station = self.stations.pop(name, None)
        if station is not None:
            station.close()

    def restart_site(self, name):
        self.stations[name] = RunningServer(build_air_server(
            self.site_dbs[name], self.to_director.url, site=name))
        self.site_relays[name].server.point_at(self.stations[name].url)

    def block_site(self, name):
        self.site_relays[name].server.point_at(None)

    def unblock_site(self, name):
        self.site_relays[name].server.point_at(self.stations[name].url)

    def block_desk_link(self):
        self.to_director.server.point_at(None)

    def restore_desk_link(self):
        self.to_director.server.point_at(self.director.url)

    def restart(self):
        self.stop_director()
        self.stop_air()
        for station in self.stations.values():
            station.close()
        self.stations = {}
        self.start_director()
        if self.sites:
            self.start_sites()
        else:
            self.start_air()

    def close(self):
        self.stop_director()
        self.stop_air()
        for station in self.stations.values():
            station.close()
        self.stations = {}
        for relay in (self.to_director, self.to_air, *self.site_relays.values()):
            if relay is not None:
                relay.close()
        for relay in getattr(self, '_extra_relays', []):
            relay.close()

    def source(self, data):
        return request_json(self.director.url, '/sources', data)

    def program(self, data):
        return request_json(self.director.url, '/programs', data)

    def dispatch(self, beat, request=None, show='evening'):
        return request_json(self.director.url, '/dispatches', {
            'show': show, 'beat': beat, 'request': request or f'send-{beat}',
        })

    def play(self, beat, request=None, show='evening', via_relay=False):
        endpoint = self.to_air if via_relay else self.air
        return request_json(endpoint.url, '/air', {
            'show': show, 'beat': beat, 'request': request or f'air-{beat}',
        })

    def receipt(self, request, show='evening'):
        return request_json(self.air.url, f'/receipts/{show}/{request}')

    def finish(self, show='evening'):
        return request_json(self.director.url, '/closeouts', {'show': show})

    def closeout(self, show='evening'):
        return request_json(self.director.url, f'/closeouts/{show}')

    def output(self, show='evening'):
        with open_database(self.air_db) as db:
            return read_output_log(db, show)

    def simulcast(self, payload):
        return request_json(self.director.url, '/simulcasts', payload)

    def install(self, simulcast, request, site='north'):
        return request_json(self.stations[site].url,
                            f'/simulcasts/{simulcast}/install', {'request': request})

    def prepare_tail(self, simulcast, request, site='north'):
        return request_json(self.stations[site].url,
                            f'/simulcasts/{simulcast}/prepare-tail', {'request': request})

    def decision(self, simulcast, request, tail):
        return request_json(self.director.url, f'/simulcasts/{simulcast}/decision',
                            {'request': request, 'tail': tail})

    def play_opening(self, site, show, beat, opening, request=None):
        return request_json(self.stations[site].url, '/air', {
            'show': show, 'beat': beat, 'opening': opening,
            'request': request or f'{show}-opening-{beat}'})

    def play_tail(self, site, show, beat, request=None):
        return request_json(self.stations[site].url, '/air', {
            'show': show, 'beat': beat,
            'request': request or f'{show}-tail-{beat}'})

    def site_play(self, site, show, beat, request=None):
        return request_json(self.stations[site].url, '/air', {
            'show': show, 'beat': beat, 'request': request or f'{show}-air-{beat}'})

    def station_receipt(self, site, show, request):
        return request_json(self.stations[site].url, f'/receipts/{show}/{request}')

    def simulcast_closeout(self, simulcast, request='sign'):
        return request_json(self.director.url, f'/simulcasts/{simulcast}/closeout',
                            {'request': request})

    def simulcast_info(self, simulcast, site=None):
        base = self.stations[site].url if site else self.director.url
        return request_json(base, f'/simulcasts/{simulcast}')


def track(source, kind, start, samples):
    return {'source': source, 'kind': kind, 'start': start, 'end': start + len(samples) - 1,
            'frames': [{'position': start + offset, 'sample': sample}
                       for offset, sample in enumerate(samples)]}


def parameters(**overrides):
    return {'show': 'evening', 'caller': 'calls', 'station': 'ident',
            'start': 20, 'end': 23, 'delay': 0, 'station_start': 21,
            'mode': 'release', **overrides}


class RadioTestCase(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory(prefix='radio-test-'))
        self.radio = Bench(folder)
        self.addCleanup(self.radio.close)
        self.radio.start()

    def expect_status(self, expected, response):
        status, payload = response
        self.assertEqual(status, expected, payload)
        return payload

    def register_tracks(self, caller=(71, 0, 73), station=(90,), caller_start=10):
        self.expect_status(200, self.radio.source(track('calls', 'caller', caller_start, caller)))
        self.expect_status(200, self.radio.source(track('ident', 'station', 0, station)))

    def release_program(self, **overrides):
        return self.expect_status(200, self.radio.program(parameters(**overrides)))


class SimulcastTestCase(TestCase):
    """Two broadcast sites, A on north and B on south, with the fixture catalog."""

    policy = None

    def setUp(self):
        folder = self.enterContext(TemporaryDirectory(prefix='radio-sim-'))
        self.radio = Bench(folder, sites=('north', 'south'), policy=self.policy)
        self.addCleanup(self.radio.close)
        self.radio.start()
        for payload in fixture_tracks():
            self.expect_status(200, self.radio.source(payload))
        for _, show, station in SITE_PAIR:
            self.expect_status(200, self.radio.program(parameters(
                show=show, station=station, delay=0, station_start=21, start=20, end=23)))

    def expect_status(self, expected, response):
        status, payload = response
        self.assertEqual(status, expected, payload)
        return payload

    def register(self, no_match=False, request='pair', policy=None):
        payload = fixture_registration(no_match=no_match, request=request)
        if policy is not None:
            payload['policy'] = policy
        return self.expect_status(200, self.radio.simulcast(payload))

    def install_both(self, request='install', simulcast='pair'):
        for site in ('north', 'south'):
            self.expect_status(200, self.radio.install(simulcast, f'{request}-{site}', site))

    def dispatch_ordinary(self, beat):
        for site, show in (('north', 'A'), ('south', 'B')):
            self.radio.to_air.server.point_at(self.radio.stations[site].url)
            self.expect_status(200, request_json(self.radio.director.url, '/dispatches',
                                                 {'show': show, 'beat': beat,
                                                  'request': f'{show}-send-{beat}'}))

    def play_ordinary(self, beat):
        for site, show in (('north', 'A'), ('south', 'B')):
            self.expect_status(200, self.radio.site_play(site, show, beat))

    def play_openings(self, first='A1', second='B2'):
        played = {}
        for site, show, opening in (('north', 'A', first), ('south', 'B', second)):
            played[site] = self.expect_status(
                200, self.radio.play_opening(site, show, 21, opening))
        return played

    def ready_for_protected_beats(self, first='A1', second='B2'):
        self.register()
        self.install_both()
        self.dispatch_ordinary(20)
        self.play_ordinary(20)
        self.play_openings(first=first, second=second)
        return self

    def finalize_tails(self, request='prepare', decision_request='decide', tail=None):
        decision = self.expect_status(200, self.radio.decision(
            'pair', decision_request, tail or {'source': 'Y', 'position': 7}))
        prepared = {}
        for site in ('north', 'south'):
            prepared[site] = self.expect_status(
                200, self.radio.prepare_tail('pair', f'{request}-{site}', site))
        return decision, prepared

    def play_tails(self):
        played = {}
        for site, show in (('north', 'A'), ('south', 'B')):
            played[site] = self.expect_status(200, self.radio.play_tail(site, show, 22))
        return played

    def finish_legs(self):
        for site, show in (('north', 'A'), ('south', 'B')):
            self.radio.to_air.server.point_at(self.radio.stations[site].url)
            self.expect_status(200, self.radio.dispatch(23, show=show))
        for site, show in (('north', 'A'), ('south', 'B')):
            self.expect_status(200, self.radio.site_play(site, show, 23))

