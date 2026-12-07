import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connect() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS records "
                "(id TEXT PRIMARY KEY, category TEXT NOT NULL, payload TEXT NOT NULL)"
            )
            connection.execute("CREATE INDEX IF NOT EXISTS category_index ON records(category)")

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def get(self, identity) -> dict | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT payload FROM records WHERE id = ?", (str(identity),)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, identity, data: dict, category: str = "", *, replace: bool = True):
        statement = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
        with self.connect() as connection:
            connection.execute(
                f"{statement} INTO records(id, category, payload) VALUES (?, ?, ?)",
                (str(identity), category, json.dumps(data, ensure_ascii=False)),
            )

    def list(self, category: str) -> list[dict]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM records WHERE category = ? ORDER BY rowid", (category,)
            ).fetchall()
        return [json.loads(row[0]) for row in rows]
