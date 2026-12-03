import json
from dataclasses import dataclass

from dispatch.commands import DispatchCommand
from radio_http import APIError


@dataclass(frozen=True)
class DispatchRecord:
    command: DispatchCommand
    accepted: bool

    def as_payload(self):
        return {'status': 'accepted' if self.accepted else 'pending',
                'command': self.command.as_payload()}


def init_dispatch_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS dispatch_records (
            show TEXT NOT NULL REFERENCES program_releases(show),
            request TEXT NOT NULL,
            command TEXT NOT NULL,
            accepted INTEGER NOT NULL DEFAULT 0 CHECK (accepted IN (0, 1)),
            PRIMARY KEY (show, request)
        )
    ''')


class DispatchStore:
    def __init__(self, db):
        self.db = db

    def get(self, show, request):
        row = self.db.execute('''
            SELECT command, accepted FROM dispatch_records WHERE show = ? AND request = ?
        ''', (show, request)).fetchone()
        if row is None:
            return None
        return DispatchRecord(DispatchCommand.from_payload(json.loads(row['command'])),
                              bool(row['accepted']))

    def bind(self, command):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            prior = self.get(command.show, command.request)
            if prior is not None:
                if prior.command != command:
                    raise APIError(409, 'dispatch number already binds a different command')
                return prior
            self.db.execute('''
                INSERT INTO dispatch_records (show, request, command) VALUES (?, ?, ?)
            ''', (command.show, command.request, json.dumps(command.as_payload())))
            return DispatchRecord(command, False)

    def mark_accepted(self, command):
        with self.db:
            row = self.db.execute('''
                UPDATE dispatch_records SET accepted = 1
                WHERE show = ? AND request = ? AND command = ?
            ''', (command.show, command.request, json.dumps(command.as_payload())))
            if row.rowcount != 1:
                raise APIError(409, 'admission does not match the original dispatch')
            return DispatchRecord(command, True)
