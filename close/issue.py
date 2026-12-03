import json

from close.evidence import collect_evidence
from close.lookup import read_closeout
from close.summary import summarize_closeout
from close.verify import verify_evidence


def init_closeout_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS closeouts (
            show TEXT PRIMARY KEY REFERENCES program_releases(show),
            closeout TEXT NOT NULL
        )
    ''')


def save_closeout_once(db, summary):
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''
            INSERT INTO closeouts VALUES (?, ?) ON CONFLICT (show) DO NOTHING
        ''', (summary.show, json.dumps(summary.as_payload())))
        return read_closeout(db, summary.show)


def finish_show(db, air_url, show):
    existing = read_closeout(db, show)
    if existing is not None:
        return 200, existing

    evidence = collect_evidence(db, air_url, show)
    pending = {'show': show, 'status': 'pending', 'missing': None}
    if evidence.receipts is not None:
        check = verify_evidence(evidence)
        if not check.missing:
            return 200, save_closeout_once(db, summarize_closeout(show, check))
        pending['missing'] = list(check.missing)

    # Another operator may have signed using a later, complete snapshot.
    existing = read_closeout(db, show)
    return (200, existing) if existing is not None else (202, pending)
