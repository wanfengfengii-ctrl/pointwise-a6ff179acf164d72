import json
import re
import sqlite3
from contextlib import contextmanager
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit
from urllib.request import ProxyHandler, Request, build_opener


class APIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class PeerUnavailable(Exception):
    pass


IDENTIFIER = re.compile(r'[A-Za-z0-9_-]{1,64}')
HTTP_CLIENT = build_opener(ProxyHandler({}))


def identifier(value, field):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise APIError(422, f'invalid {field}')
    return value


def integer(value, field):
    if type(value) is not int or not -(2**63) <= value < 2**63:
        raise APIError(422, f'{field} must be a signed 64-bit integer')
    return value


def object_value(value):
    if not isinstance(value, dict):
        raise APIError(422, 'expected a JSON object')
    return value


def read_json_body(headers, stream):
    try:
        size = int(headers.get('Content-Length', ''))
        if size <= 0:
            raise ValueError('nonpositive content length')
        raw = stream.read(size)
        if len(raw) != size:
            raise ValueError('incomplete body')
        return object_value(json.loads(raw.decode('utf-8')))
    except (UnicodeError, ValueError) as exc:
        raise APIError(422, 'invalid JSON body') from exc


def loopback_url(value):
    parts = urlsplit(value)
    if (parts.scheme != 'http' or parts.hostname != '127.0.0.1' or
            parts.port is None or parts.port == 0 or
            parts.netloc != f'127.0.0.1:{parts.port}' or
            parts.path not in ('', '/') or parts.query or parts.fragment):
        raise ValueError('peer must be http://127.0.0.1:PORT')
    return value.rstrip('/')


def request_json(base_url, path, payload=None, site=None):
    content = None if payload is None else json.dumps(payload).encode('utf-8')
    headers = {'Content-Type': 'application/json'}
    if site is not None:
        headers['X-Radio-Site'] = site
    request = Request(base_url + path, data=content, headers=headers)
    try:
        try:
            response = HTTP_CLIENT.open(request, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            data = object_value(json.loads(response.read().decode('utf-8')))
            return response.code, data
    except (OSError, HTTPException, UnicodeError, ValueError, APIError) as exc:
        raise PeerUnavailable(path) from exc


@contextmanager
def open_database(path):
    db = sqlite3.connect(path, timeout=5)
    try:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        yield db
    finally:
        db.close()


class ServiceServer(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, port, handler, database, peer=None, air_sites=None):
        self.database = database
        self.peer = None if peer is None else loopback_url(peer)
        self.air_sites = {name: loopback_url(url) for name, url in (air_sites or {}).items()}
        super().__init__(('127.0.0.1', port), handler)


def parse_site_map(values):
    parsed = {}
    for value in values or ():
        name, separator, url = value.partition('=')
        if not separator or not name:
            raise ValueError('air site entries must be name=url')
        parsed[identifier(name, 'site')] = loopback_url(url)
    return parsed


class JSONHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._handle('GET')

    def do_POST(self):
        self._handle('POST')

    def _handle(self, method):
        path = urlsplit(self.path).path
        parts = tuple(unquote(part) for part in path[1:].split('/'))
        try:
            payload = read_json_body(self.headers, self.rfile) if method == 'POST' else None
            with open_database(self.server.database) as db:
                status, response = self.route(db, method, parts, payload)
        except APIError as exc:
            status, response = exc.status, {'error': str(exc)}
        except sqlite3.Error as exc:
            self.log_error('storage error: %s', exc)
            status, response = 500, {'error': 'storage error'}
        raw = json.dumps(response, allow_nan=False).encode('utf-8')
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
