CREATE TABLE queues (
    name TEXT PRIMARY KEY,
    concurrency INTEGER NOT NULL,
    on_failure TEXT NOT NULL,
    on_done TEXT NOT NULL DEFAULT 'running',
    paused INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue TEXT NOT NULL REFERENCES queues(name),
    position INTEGER NOT NULL,
    spec TEXT NOT NULL,
    state TEXT NOT NULL,
    reason TEXT,
    created REAL NOT NULL
);

CREATE TABLE tasks (
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    state TEXT NOT NULL,
    reason TEXT,
    patch TEXT, -- JSON [[start, end], ...]: frame ranges of a video task to encode again
    PRIMARY KEY (job_id, idx)
);

CREATE TABLE interpreters (
    folder TEXT PRIMARY KEY,
    python TEXT NOT NULL
);
