"""SQLite FTS5 schema and synchronization for entries."""

from sqlalchemy.engine import Connection

FTS_STATEMENTS = (
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
        title, content, summary, entry_id UNINDEXED, user_id UNINDEXED, tokenize='unicode61'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS entries_fts_ai AFTER INSERT ON entries BEGIN
        INSERT INTO entries_fts(rowid, title, content, summary, entry_id, user_id)
        VALUES (new.id, coalesce(new.title, ''), coalesce(new.content, ''),
                coalesce(new.summary, ''), new.id, new.user_id);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS entries_fts_au AFTER UPDATE OF title, content, summary, user_id
    ON entries BEGIN
        DELETE FROM entries_fts WHERE rowid = old.id;
        INSERT INTO entries_fts(rowid, title, content, summary, entry_id, user_id)
        VALUES (new.id, coalesce(new.title, ''), coalesce(new.content, ''),
                coalesce(new.summary, ''), new.id, new.user_id);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS entries_fts_ad AFTER DELETE ON entries BEGIN
        DELETE FROM entries_fts WHERE rowid = old.id;
    END
    """,
)

DROP_FTS_STATEMENTS = (
    "DROP TRIGGER IF EXISTS entries_fts_ai",
    "DROP TRIGGER IF EXISTS entries_fts_au",
    "DROP TRIGGER IF EXISTS entries_fts_ad",
    "DROP TABLE IF EXISTS entries_fts",
)


def install_fts(connection: Connection) -> None:
    for statement in FTS_STATEMENTS:
        connection.exec_driver_sql(statement)


def remove_fts(connection: Connection) -> None:
    for statement in DROP_FTS_STATEMENTS:
        connection.exec_driver_sql(statement)
