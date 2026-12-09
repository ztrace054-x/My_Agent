"""Additive workspace migration in the conversation database transaction."""

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS security_projects(
        id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('pentest','bug_bounty')),
        name TEXT NOT NULL, created TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS security_records(
        seq INTEGER PRIMARY KEY, project TEXT NOT NULL REFERENCES security_projects(id),
        id TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, parent TEXT, data TEXT NOT NULL,
        created TEXT NOT NULL, UNIQUE(project,id),
        FOREIGN KEY(project,parent) REFERENCES security_records(project,id)
    )""",
    """CREATE INDEX IF NOT EXISTS security_records_lookup
       ON security_records(project,kind,parent,seq)""",
    """CREATE INDEX IF NOT EXISTS security_records_history ON security_records(project,seq)""",
    """CREATE TABLE IF NOT EXISTS agent_tasks(
        id TEXT PRIMARY KEY, project TEXT NOT NULL, finding TEXT NOT NULL,
        owner TEXT NOT NULL, expires REAL NOT NULL, plan TEXT NOT NULL,
        grants TEXT NOT NULL, checkpoints TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
        FOREIGN KEY(project,finding) REFERENCES security_records(project,id)
    )""",
    """CREATE INDEX IF NOT EXISTS agent_tasks_finding ON agent_tasks(project,finding)""",
    """CREATE INDEX IF NOT EXISTS agent_tasks_active ON agent_tasks(expires) WHERE active=1""",
    """CREATE INDEX IF NOT EXISTS agent_tasks_deadline ON agent_tasks(expires)""",
)
