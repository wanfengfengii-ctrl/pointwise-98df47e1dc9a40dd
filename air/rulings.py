"""Air-side storage and atomic adjudication of caller-frame muting rulings.

The play service is the only observer that knows which beats have actually been
realized.  Installing a ruling inside one immediate transaction therefore
decides the real order between muting and playback: output rows committed
before the ruling are reported as ``aired`` and keep their original receipts,
while every remaining target beat is bound to silence.
"""
import json
from dataclasses import dataclass

from air.shows import remember_show
from radio_http import APIError, identifier, integer, object_value


def init_ruling_schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS air_mute_rulings (
            show TEXT PRIMARY KEY REFERENCES air_shows(show),
            request TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL,
            start INTEGER NOT NULL,
            end INTEGER NOT NULL,
            aired TEXT NOT NULL,
            muted_start INTEGER NOT NULL,
            muted_end INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS air_mute_targets (
            show TEXT NOT NULL,
            beat INTEGER NOT NULL,
            position INTEGER NOT NULL,
            PRIMARY KEY (show, beat)
        );
    ''')


@dataclass(frozen=True)
class MuteTarget:
    beat: int
    position: int


def read_ruling(db, show):
    row = db.execute('''
        SELECT show, request, source, start, end, aired, muted_start, muted_end
        FROM air_mute_rulings WHERE show = ?
    ''', (show,)).fetchone()
    if row is None:
        return None
    return {
        'show': row['show'], 'request': row['request'], 'source': row['source'],
        'start': row['start'], 'end': row['end'],
        'aired': tuple(json.loads(row['aired'])),
        'muted_start': row['muted_start'], 'muted_end': row['muted_end'],
    }


def read_target(db, show, beat):
    row = db.execute('''
        SELECT beat, position FROM air_mute_targets WHERE show = ? AND beat = ?
    ''', (show, beat)).fetchone()
    return None if row is None else MuteTarget(row['beat'], row['position'])


def ruling_payload(ruling):
    return {
        'show': ruling['show'],
        'request': ruling['request'],
        'source': ruling['source'],
        'start': ruling['start'],
        'end': ruling['end'],
        'status': 'applied',
        'aired': list(ruling['aired']),
        'muted': {'start': ruling['muted_start'], 'end': ruling['muted_end']},
    }


def _parse_install(payload):
    row = object_value(payload)
    show = identifier(row.get('show'), 'show')
    request = identifier(row.get('request'), 'request')
    source = identifier(row.get('source'), 'source')
    start = integer(row.get('start'), 'start')
    end = integer(row.get('end'), 'end')
    window_start = integer(row.get('window_start'), 'window_start')
    window_end = integer(row.get('window_end'), 'window_end')
    raw_targets = row.get('targets')
    if not isinstance(raw_targets, list):
        raise APIError(422, 'targets must be a list')
    targets = tuple(MuteTarget(integer(object_value(t).get('beat'), 'beat'),
                               integer(object_value(t).get('position'), 'position'))
                    for t in raw_targets)
    return show, request, source, start, end, window_start, window_end, targets


def install_ruling(db, payload):
    """Install a ruling atomically.

    Returns ``('applied', payload)`` for a new or idempotently replayed ruling,
    ``('all_aired', None)`` when every target already has output, or
    ``('conflict', other_request)`` when another request owns the show.
    """
    show, request, source, start, end, win_start, win_end, targets = _parse_install(payload)
    with db:
        db.execute('BEGIN IMMEDIATE')
        remember_show(db, show, win_start, win_end)

        existing = read_ruling(db, show)
        if existing is not None:
            if existing['request'] == request:
                return 'applied', ruling_payload(existing)
            return 'conflict', existing['request']

        aired = []
        pending = []
        for target in sorted(targets, key=lambda item: item.position):
            realized = db.execute(
                'SELECT 1 FROM air_output WHERE show = ? AND beat = ?',
                (show, target.beat)).fetchone()
            if realized is not None:
                aired.append(target.position)
            else:
                pending.append(target)

        if not pending:
            return 'all_aired', None

        muted_start = min(target.position for target in pending)
        db.execute('''
            INSERT INTO air_mute_rulings
                (show, request, source, start, end, aired, muted_start, muted_end)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (show, request, source, start, end, json.dumps(aired),
              muted_start, end))
        db.executemany('''
            INSERT INTO air_mute_targets (show, beat, position) VALUES (?, ?, ?)
        ''', ((show, target.beat, target.position) for target in pending))

        ruling = read_ruling(db, show)
        return 'applied', ruling_payload(ruling)
