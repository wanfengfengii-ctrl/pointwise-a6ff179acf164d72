import json


def read_closeout(db, show):
    row = db.execute('SELECT closeout FROM closeouts WHERE show = ?', (show,)).fetchone()
    return None if row is None else json.loads(row['closeout'])
