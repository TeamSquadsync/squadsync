r"""Copy everything from the SQLite file into a MySQL database, keeping every id.

    $env:DATABASE_URL = "mysql://user:password@host:3306/squadsync?ssl=true"
    backend\.venv\Scripts\python backend\scripts\copy_sqlite_to_mysql.py            # refuses if MySQL already has data
    backend\.venv\Scripts\python backend\scripts\copy_sqlite_to_mysql.py --replace  # empties MySQL first

You only need this to keep accounts and projects that people created. The fictional demo data is
created automatically on first start, so a fresh MySQL database needs no copying at all.
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db_mysql  # noqa: E402
from app.config import settings  # noqa: E402


def main() -> int:
    replace = "--replace" in sys.argv
    paths = [a for a in sys.argv[1:] if not a.startswith("--")]
    source_path = paths[0] if paths else settings.db_path
    if not settings.database_url.startswith("mysql"):
        print("Set DATABASE_URL to the MySQL database first (mysql://user:password@host:3306/name).")
        return 1
    if not Path(source_path).exists():
        print(f"SQLite file not found: {source_path}")
        return 1

    source = sqlite3.connect(source_path)
    source.row_factory = sqlite3.Row
    db_mysql.init_db()
    target = db_mysql.connect()
    try:
        existing = sum(target.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"] for t in db_mysql.TABLES)
        if existing and not replace:
            print(f"The MySQL database already holds {existing} rows. Nothing was copied.\n"
                  f"Run again with --replace to empty it first.")
            return 1
        if existing:
            db_mysql.drop_everything()
            db_mysql.init_db()

        print(f"Copying {source_path} -> MySQL")
        target.execute("SET FOREIGN_KEY_CHECKS = 0")           # tables refer to each other; load first, check after
        target.raw.begin()
        total = 0
        for table in db_mysql.TABLES:
            if not source.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
                print(f"  {table:16} (not in this SQLite file)")
                continue
            rows = source.execute(f"SELECT * FROM {table}").fetchall()
            # Copy only real, shared columns (MySQL's generated column `live` works itself out).
            wanted = {r["Field"] for r in target.execute(f"SHOW COLUMNS FROM {table}") if "GENERATED" not in r["Extra"].upper()}
            columns = [c for c in (rows[0].keys() if rows else []) if c in wanted]
            if rows:
                marks = ",".join("?" * len(columns))
                names = ",".join(f"`{c}`" for c in columns)
                target.executemany(f"INSERT INTO {table} ({names}) VALUES ({marks})",
                                   [tuple(row[c] for c in columns) for row in rows])
            print(f"  {table:16} {len(rows):5} rows")
            total += len(rows)
        target.raw.commit()
        target.execute("SET FOREIGN_KEY_CHECKS = 1")

        # Prove the copy: the same number of rows in every table.
        wrong = []
        for table in db_mysql.TABLES:
            if source.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
                a = source.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                b = target.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
                if a != b:
                    wrong.append(f"{table}: SQLite {a}, MySQL {b}")
        if wrong:
            print("Row counts differ:\n  " + "\n  ".join(wrong))
            return 1
        print(f"Done. {total} rows copied and every table's row count matches.")
        return 0
    finally:
        target.close()
        source.close()


if __name__ == "__main__":
    sys.exit(main())
