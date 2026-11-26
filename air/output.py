from dataclasses import dataclass

from program.schedule import ScheduledBeat


@dataclass(frozen=True)
class OutputEvent:
    sequence: int
    show: str
    frame: ScheduledBeat
    mute: str | None = None


def init_output_schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS air_output (
            sequence INTEGER PRIMARY KEY,
            show TEXT NOT NULL,
            beat INTEGER NOT NULL,
            kind TEXT NOT NULL,
            source TEXT,
            position INTEGER,
            sample INTEGER NOT NULL,
            mute TEXT,
            UNIQUE (show, beat)
        )
    ''')
    # Lightweight migration for databases created before interval muting.
    columns = {row['name'] for row in db.execute('PRAGMA table_info(air_output)')}
    if 'mute' not in columns:
        db.execute('ALTER TABLE air_output ADD COLUMN mute TEXT')


def append_output(db, show, frame: ScheduledBeat, mute=None):
    cursor = db.execute('''
        INSERT INTO air_output (show, beat, kind, source, position, sample, mute)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (show, frame.beat, frame.kind, frame.source, frame.position, frame.sample, mute))
    return OutputEvent(cursor.lastrowid, show, frame, mute)


def read_output_log(db, show):
    rows = db.execute('''
        SELECT sequence, show, beat, kind, source, position, sample, mute
        FROM air_output WHERE show = ? ORDER BY sequence
    ''', (show,))
    return tuple(OutputEvent(row['sequence'], row['show'],
                            ScheduledBeat(row['beat'], row['kind'], row['source'],
                                          row['position'], row['sample']),
                            row['mute'])
                 for row in rows)
