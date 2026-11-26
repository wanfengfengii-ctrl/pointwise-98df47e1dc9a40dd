"""Director-side mute request records, target resolution and presentations."""
import json

from radio_http import APIError


def init_mute_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS mute_requests (
            show TEXT NOT NULL REFERENCES program_releases(show),
            request TEXT NOT NULL,
            source TEXT NOT NULL,
            start INTEGER NOT NULL,
            end INTEGER NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('pending', 'applied', 'denied')),
            aired TEXT,
            muted_start INTEGER,
            muted_end INTEGER,
            deny_reason TEXT,
            PRIMARY KEY (show, request)
        )
    ''')
    db.execute('''
        CREATE UNIQUE INDEX IF NOT EXISTS mute_one_applied_per_show
        ON mute_requests (show) WHERE state = 'applied'
    ''')


def resolve_targets(released, source, start, end):
    """Return ``((beat, position), ...)`` for every frame in [start, end).

    Every integer original-frame number in the half-open interval must be a
    scheduled caller beat of the same released caller track.  Station beats and
    program silence never participate.
    """
    length = end - start
    if length <= 0:
        raise APIError(422, 'mute interval is empty')

    by_position = {}
    for beat in released.schedule.beats:
        if beat.kind == 'caller' and beat.source == source and beat.position is not None:
            by_position[beat.position] = beat

    # The interval cannot contain more frames than the schedule itself.  This
    # also avoids iterating a pathologically large signed-64 range.
    if length > len(by_position):
        raise APIError(422, 'mute interval contains frames not scheduled as caller')

    targets = []
    for position in range(start, end):
        beat = by_position.get(position)
        if beat is None:
            raise APIError(422, 'mute interval contains frames not scheduled as caller')
        targets.append((beat.beat, position))
    return tuple(targets)


def read_request(db, show, request):
    return db.execute(
        'SELECT * FROM mute_requests WHERE show = ? AND request = ?',
        (show, request)).fetchone()


def read_applied_for_show(db, show):
    return db.execute(
        "SELECT * FROM mute_requests WHERE show = ? AND state = 'applied'",
        (show,)).fetchone()


def insert_pending(db, show, request, source, start, end):
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''
            INSERT INTO mute_requests (show, request, source, start, end, state)
            VALUES (?, ?, ?, ?, ?, 'pending')
        ''', (show, request, source, start, end))


def reserve_pending(db, show, request, source, start, end):
    """Atomically bind a new number or reuse a concurrent same-number binding."""
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = read_request(db, show, request)
        if row is not None:
            if parameters_of(row) != (source, start, end):
                raise APIError(409, 'mute request number already binds different parameters')
            return row
        other = read_applied_for_show(db, show)
        if other is not None:
            raise APIError(409, 'this show already has an effective mute under another request')
        db.execute('''
            INSERT INTO mute_requests (show, request, source, start, end, state)
            VALUES (?, ?, ?, ?, ?, 'pending')
        ''', (show, request, source, start, end))
        return read_request(db, show, request)


def mark_applied(db, show, request, aired, muted_start, muted_end):
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''
            UPDATE mute_requests
            SET state = 'applied', aired = ?, muted_start = ?, muted_end = ?,
                deny_reason = NULL
            WHERE show = ? AND request = ?
        ''', (json.dumps(list(aired)), muted_start, muted_end, show, request))
    return read_request(db, show, request)


def mark_denied(db, show, request, reason):
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''
            UPDATE mute_requests
            SET state = 'denied', deny_reason = ?
            WHERE show = ? AND request = ?
        ''', (reason, show, request))
    return read_request(db, show, request)


def parameters_of(row):
    return row['source'], row['start'], row['end']


def pending_body(row):
    return {'show': row['show'], 'request': row['request'],
            'source': row['source'], 'start': row['start'], 'end': row['end'],
            'status': 'pending'}


def applied_body(row):
    return {'show': row['show'], 'request': row['request'],
            'source': row['source'], 'start': row['start'], 'end': row['end'],
            'status': 'applied',
            'aired': list(json.loads(row['aired'] or '[]')),
            'muted': {'start': row['muted_start'], 'end': row['muted_end']}}


def denied_error(row):
    if row['deny_reason'] == 'conflict':
        return APIError(409, 'a different effective mute already applies to this show')
    return APIError(409, 'every target frame has already aired')
