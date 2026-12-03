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
    def __init__(self, folder):
        self.director_db = Path(folder) / 'director.sqlite'
        self.air_db = Path(folder) / 'air.sqlite'
        self.director = None
        self.air = None
        self.to_air = None
        self.to_director = None

    def start(self):
        self.to_air = RunningServer(FaultRelay())
        self.to_director = RunningServer(FaultRelay())
        self.start_director()
        self.start_air()

    def start_director(self):
        self.director = RunningServer(build_director_server(self.director_db, self.to_air.url))
        self.to_director.server.point_at(self.director.url)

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

    def restart(self):
        self.stop_director()
        self.stop_air()
        self.start_director()
        self.start_air()

    def close(self):
        self.stop_director()
        self.stop_air()
        for relay in (self.to_director, self.to_air):
            if relay is not None:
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
