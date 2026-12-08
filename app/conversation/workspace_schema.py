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
)
