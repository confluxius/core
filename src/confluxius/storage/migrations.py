"""Schema migrations. MIGRATIONS[n - 1] turns schema version n - 1 into n.

Never change a released entry; append a new one. Each script runs in one
transaction together with the version bump. Decimal values are stored as TEXT
so that they come back exactly.
"""

MIGRATIONS: tuple[str, ...] = (
    # 1: metadata, last states, statistics (filled from phase 7)
    """
    CREATE TABLE devices (
        uid TEXT PRIMARY KEY,
        integration TEXT NOT NULL,
        device_key TEXT NOT NULL,
        name TEXT NOT NULL,
        manufacturer TEXT NOT NULL,
        model TEXT NOT NULL,
        firmware TEXT NOT NULL
    );
    CREATE TABLE entities (
        uid TEXT PRIMARY KEY,
        device_uid TEXT NOT NULL,
        point TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        name TEXT NOT NULL,
        entity_type TEXT NOT NULL,
        measurement_class TEXT NOT NULL,
        unit TEXT,
        value_behavior TEXT NOT NULL,
        sign_convention TEXT NOT NULL,
        role TEXT NOT NULL,
        source_rank INTEGER NOT NULL,
        orphaned INTEGER NOT NULL,
        overrides TEXT NOT NULL
    );
    CREATE UNIQUE INDEX entities_entity_id ON entities (entity_id);
    CREATE TABLE last_states (
        entity_uid TEXT PRIMARY KEY,
        value_type TEXT NOT NULL,
        value TEXT,
        measured_at TEXT NOT NULL,
        received_at TEXT NOT NULL,
        quality TEXT NOT NULL,
        flags TEXT NOT NULL
    );
    CREATE TABLE statistics (
        entity_uid TEXT NOT NULL,
        period_seconds INTEGER NOT NULL,
        period_start INTEGER NOT NULL,
        utc_offset_seconds INTEGER NOT NULL,
        mean TEXT,
        minimum TEXT,
        maximum TEXT,
        increase TEXT,
        PRIMARY KEY (entity_uid, period_seconds, period_start)
    );
    """,
    # 2: values for the placeholders of an entity's name text (JSON object)
    "ALTER TABLE entities ADD COLUMN name_params TEXT NOT NULL DEFAULT '{}';",
    # 3: raw history; the entity is a small number, no row id, time in UTC milliseconds
    """
    CREATE TABLE history_entities (
        id INTEGER PRIMARY KEY,
        entity_uid TEXT NOT NULL UNIQUE
    );
    CREATE TABLE raw_history (
        entity INTEGER NOT NULL,
        ts INTEGER NOT NULL,
        value_type INTEGER NOT NULL,
        value TEXT,
        quality INTEGER NOT NULL,
        PRIMARY KEY (entity, ts)
    ) WITHOUT ROWID;
    """,
    # 4: hourly statistics get the valid time (milliseconds) and the energy per direction of a
    # power; the last counted reading of each counter is kept for the next start
    """
    ALTER TABLE statistics ADD COLUMN valid_ms INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE statistics ADD COLUMN energy_positive TEXT;
    ALTER TABLE statistics ADD COLUMN energy_negative TEXT;
    CREATE TABLE statistics_counters (
        entity_uid TEXT PRIMARY KEY,
        last_value TEXT NOT NULL
    );
    """,
    # 5: a running number per history row (older rows have none) with its stored counter, and
    # what export targets that read the history keep: their position and gap, the values they
    # must not get or get only from a number on, and the values the user removed
    """
    ALTER TABLE raw_history ADD COLUMN seq INTEGER;
    CREATE INDEX raw_history_seq ON raw_history (seq) WHERE seq IS NOT NULL;
    CREATE TABLE history_sequence (
        one INTEGER PRIMARY KEY CHECK (one = 1),
        last INTEGER NOT NULL
    );
    INSERT INTO history_sequence VALUES (1, 0);
    CREATE TABLE export_targets (
        target TEXT PRIMARY KEY,
        binding TEXT NOT NULL,
        position INTEGER NOT NULL,
        gap_seq INTEGER,
        gap_first_ms INTEGER,
        gap_last_ms INTEGER
    ) WITHOUT ROWID;
    CREATE TABLE export_entities (
        target TEXT NOT NULL,
        entity_uid TEXT NOT NULL,
        excluded INTEGER NOT NULL,
        start_seq INTEGER,
        PRIMARY KEY (target, entity_uid)
    ) WITHOUT ROWID;
    CREATE TABLE export_removed (entity_uid TEXT PRIMARY KEY) WITHOUT ROWID;
    """,
    # 6: the setup a device belongs to, known also while the device is silent, and whether that
    # setup was removed
    """
    ALTER TABLE devices ADD COLUMN instance TEXT NOT NULL DEFAULT '';
    ALTER TABLE devices ADD COLUMN removed INTEGER NOT NULL DEFAULT 0;
    """,
)
