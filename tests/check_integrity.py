#!/usr/bin/env python3
"""Checks schema rules, constraints, catalogue output and backups.

  check_integrity.py [--engine CMD]     default engine: ./bloodrow
"""
import argparse, random, shlex, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
import bench


def rows(e, sql):
    return [[None if v == b"\\N" else v.decode() for v in r.split(b"\t")] for r in e.one(sql)]


def refused(e, sql, part):
    try:
        e.one(sql)
    except RuntimeError as err:
        assert str(err).startswith("ERR ") and part in str(err), (sql, str(err))
    else:
        raise AssertionError(f"should have been refused ({part}): {sql}")


def same_as_sqlite(cmd, folder, n=3000):
    """Random writes against linked tables: every one must be taken or refused as SQLite does, and leave the same rows."""
    rng = random.Random(11)
    ours, ref = bench.Engine(cmd, folder / "ours"), bench.Engine(bench.reference(), folder / "ref")
    ref.one("PRAGMA foreign_keys=ON")
    num = lambda top=12: rng.choice(["NULL", *map(str, range(1, top))])
    writes = [
        lambda: f"INSERT INTO p VALUES ({num()}, {num(20)}, {num()})",
        lambda: f"INSERT INTO c VALUES ({num(40)}, {num()}, {num(20)})",
        lambda: f"INSERT INTO c (id, pid) VALUES ({num(40)}, {num()}), ({num(40)}, {num()})",
        lambda: f"UPDATE p SET {rng.choice(['id', 'code', 'n'])} = {num()} WHERE id = {num()}",
        lambda: f"UPDATE c SET {rng.choice(['pid', 'code'])} = {num()} WHERE id < {num(40)}",
        lambda: f"DELETE FROM p WHERE id = {num()}",
        lambda: f"DELETE FROM p WHERE id NOT IN (SELECT pid FROM c WHERE pid IS NOT NULL) AND n > {num()}",
        lambda: f"DELETE FROM c WHERE pid = {num()} OR id = {num(40)}",
        lambda: rng.choice(["BEGIN", "COMMIT", "ROLLBACK"]),
    ]
    refusals = 0
    for sql in ["CREATE TABLE p (id INTEGER PRIMARY KEY, code INTEGER UNIQUE, n INTEGER NOT NULL DEFAULT 1 CHECK (n < 11))",
                "CREATE TABLE c (id INTEGER PRIMARY KEY, pid INTEGER REFERENCES p(id), code INTEGER DEFAULT NULL REFERENCES p(code))",
                *(rng.choice(writes)() for _ in range(n))]:
        got = []
        for e in ours, ref:
            try:
                got.append(e.one(sql))
            except RuntimeError as err:
                assert str(err).startswith("ERR"), err
                got.append("refused")
        got += [[e.one(f"SELECT * FROM {t} ORDER BY id") for t in "pc"] for e in (ours, ref)] if "CREATE" not in sql else [0, 0]
        assert got[0] == got[1] and got[2] == got[3], (sql, got)
        refusals += got[0] == "refused"
    ours.close(), ref.close()
    print(f"random writes: {n}, {refusals} refused, all as SQLite does")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--engine", default="./bloodrow")
    args = ap.parse_args()
    cmd = args.engine
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "db"
        e = bench.Engine(cmd, path)
        e.batch([
            "CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, "
            "age INTEGER DEFAULT 18 CHECK (age >= 0), city TEXT DEFAULT 'York')",
            "CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), "
            "note TEXT DEFAULT 'none')",
            "CREATE INDEX orders_user ON orders (user_id)",
            "CREATE TABLE tags (id INTEGER PRIMARY KEY, label TEXT UNIQUE)",
            "CREATE TABLE tree (id INTEGER PRIMARY KEY, parent INTEGER REFERENCES tree(id))",
            "CREATE TABLE pair (a INTEGER, b INTEGER, PRIMARY KEY (a), UNIQUE (b), CHECK (a > 0))",
        ])

        assert rows(e, "SHOW CONSTRAINTS FROM users") == [
            ["users", "PRIMARY KEY", "id", ""],
            ["users", "NOT NULL", "email", ""],
            ["users", "DEFAULT", "age", "18"],
            ["users", "DEFAULT", "city", "York"],
            ["users", "UNIQUE", "email", ""],
            ["users", "CHECK", "", "age >= 0"],
        ], rows(e, "SHOW CONSTRAINTS FROM users")
        assert rows(e, "SHOW CONSTRAINTS FROM orders") == [
            ["orders", "PRIMARY KEY", "id", ""],
            ["orders", "NOT NULL", "user_id", ""],
            ["orders", "DEFAULT", "note", "none"],
            ["orders", "FOREIGN KEY", "user_id", "users.id"],
        ]
        assert rows(e, "SHOW INDEXES FROM orders") == [["orders", "orders_user", "user_id", "0"]]
        assert rows(e, "SHOW CONSTRAINTS FROM pair") == [
            ["pair", "PRIMARY KEY", "a", ""],
            ["pair", "UNIQUE", "b", ""],
            ["pair", "CHECK", "", "a > 0"],
        ]

        # Defaults, NOT NULL, UNIQUE, CHECK and atomic multi-row inserts.
        e.one("INSERT INTO users (email) VALUES ('a@example.com')")
        e.one("INSERT INTO users (id, email, age, city) VALUES (2, 'b@example.com', 30, 'Bath')")
        assert rows(e, "SELECT id, email, age, city FROM users ORDER BY id") == [
            ["1", "a@example.com", "18", "York"], ["2", "b@example.com", "30", "Bath"]]
        refused(e, "INSERT INTO users (id, email) VALUES (3, 'a@example.com')", "UNIQUE constraint failed: users.email")
        refused(e, "INSERT INTO users (id, email, age) VALUES (3, 'c@example.com', -1)", "CHECK constraint failed: age >= 0")
        refused(e, "INSERT INTO users (id) VALUES (3)", "NOT NULL constraint failed: users.email")
        refused(e, "INSERT INTO users (id, email) VALUES (1, 'd@example.com')", "primary key 1 already exists")
        refused(e, "INSERT INTO users (id, email) VALUES (4, 'd@example.com'), (5, 'a@example.com')",
                "UNIQUE constraint failed: users.email")
        assert rows(e, "SELECT COUNT(*) FROM users") == [["2"]]
        e.one("INSERT INTO tags (id, label) VALUES (1, NULL), (2, NULL), (3, 'x')")
        refused(e, "INSERT INTO tags (id, label) VALUES (4, 'x')", "UNIQUE constraint failed: tags.label")

        # Foreign keys: children need a parent, parents with children stay, NULL keys are allowed.
        e.one("INSERT INTO orders (id, user_id) VALUES (1, 1), (2, 2)")
        refused(e, "INSERT INTO orders (id, user_id) VALUES (3, 99)", "FOREIGN KEY constraint failed")
        refused(e, "INSERT INTO orders (id, user_id) VALUES (3, NULL)", "NOT NULL constraint failed: orders.user_id")
        refused(e, "DELETE FROM users WHERE id = 1", "FOREIGN KEY constraint failed")
        refused(e, "UPDATE users SET id = 10 WHERE id = 1", "FOREIGN KEY constraint failed")
        refused(e, "UPDATE orders SET user_id = 99 WHERE id = 1", "FOREIGN KEY constraint failed")
        e.one("UPDATE orders SET user_id = 1 WHERE id = 2")
        e.one("UPDATE users SET id = 10 WHERE id = 2")
        refused(e, "DELETE FROM users WHERE id = 1", "FOREIGN KEY constraint failed")
        e.one("INSERT INTO tree VALUES (1, NULL), (2, 1)")
        refused(e, "INSERT INTO tree VALUES (3, 9)", "FOREIGN KEY constraint failed")
        refused(e, "DELETE FROM tree WHERE id = 1", "FOREIGN KEY constraint failed")
        e.one("INSERT INTO pair VALUES (1, 5)")
        refused(e, "INSERT INTO pair VALUES (2, 5)", "UNIQUE constraint failed: pair.b")
        refused(e, "INSERT INTO pair VALUES (0, 6)", "CHECK constraint failed: a > 0")
        refused(e, "DELETE FROM users", "FOREIGN KEY constraint failed")
        refused(e, "DROP TABLE users", "orders refers to it")

        # Failed statements and rollbacks leave no partial state.
        e.one("BEGIN")
        e.one("INSERT INTO users (id, email) VALUES (7, 'g@example.com')")
        e.one("INSERT INTO orders (id, user_id) VALUES (7, 7)")
        e.one("ROLLBACK")
        assert rows(e, "SELECT COUNT(*) FROM users") == [["2"]]
        assert rows(e, "SELECT COUNT(*) FROM orders") == [["2"]]

        # Unique indexes reject existing duplicates and later ones.
        e.one("CREATE TABLE codes (id INTEGER PRIMARY KEY, code TEXT)")
        e.one("INSERT INTO codes VALUES (1, 'x'), (2, 'x')")
        refused(e, "CREATE UNIQUE INDEX codes_code ON codes (code)", "UNIQUE constraint failed: codes.code")
        e.one("DELETE FROM codes WHERE id = 2")
        e.one("CREATE UNIQUE INDEX codes_code ON codes (code)")
        refused(e, "INSERT INTO codes VALUES (3, 'x')", "UNIQUE constraint failed: codes.code")
        assert rows(e, "SHOW INDEXES FROM codes") == [["codes", "codes_code", "code", "1"]]

        stats = {r[1]: r[2:] for r in rows(e, "SHOW STATISTICS FROM users")}
        assert stats == {"id": ["2", "2", "0"], "email": ["2", "2", "0"],
                         "age": ["2", "2", "0"], "city": ["2", "2", "0"]}, stats
        e.close()

        # Constraints survive reopening from the log.
        e = bench.Engine(cmd, path)
        assert rows(e, "SHOW CONSTRAINTS FROM orders")[-1] == ["orders", "FOREIGN KEY", "user_id", "users.id"]
        refused(e, "INSERT INTO users (id, email) VALUES (11, 'a@example.com')", "UNIQUE constraint failed: users.email")
        refused(e, "INSERT INTO orders (id, user_id) VALUES (8, 99)", "FOREIGN KEY constraint failed")
        refused(e, "DELETE FROM users WHERE id = 1", "FOREIGN KEY constraint failed")
        e.close()

        # Rows from a Parquet file obey the rules too, and get the defaults.
        run = lambda *a: subprocess.run([*shlex.split(cmd), *map(str, a)], capture_output=True, text=True)
        spare, file = Path(tmp) / "spare.db", Path(tmp) / "people.parquet"
        e = bench.Engine(cmd, spare)
        e.batch(["CREATE TABLE users (id INTEGER, email TEXT)", "INSERT INTO users VALUES (20, 'a@example.com')"])
        e.close()
        assert run(spare, "export", "users", file).returncode == 0
        proc = run(path, "import", "users", file)
        assert proc.returncode == 1 and "UNIQUE constraint failed: users.email" in proc.stderr, proc
        file.unlink()
        e = bench.Engine(cmd, spare)
        e.one("UPDATE users SET email = 'z@example.com'")
        e.close()
        assert run(spare, "export", "users", file).returncode == 0 and run(path, "import", "users", file).returncode == 0
        e = bench.Engine(cmd, path)
        assert rows(e, "SELECT email, age, city FROM users WHERE id = 20") == [["z@example.com", "18", "York"]]
        e.one("DELETE FROM users WHERE id = 20")
        refused(e, "CREATE TABLE bad (id INTEGER, u TEXT REFERENCES users(id))", "same type")
        assert rows(e, "SELECT ROUND(0.49999999999999994) FROM codes") == [["0.0"]]  # SQLite before 3.46 says 1
        e.close()

        # A backup is a self-contained packed snapshot, with rules intact, and never overwrites a file.
        snap = Path(tmp) / "snap.db"
        proc = run(path, "backup", snap)
        assert proc.returncode == 0 and snap.exists(), (proc.returncode, proc.stderr)
        e = bench.Engine(cmd, snap)
        assert rows(e, "SELECT id, email, age, city FROM users ORDER BY id") == [
            ["1", "a@example.com", "18", "York"], ["10", "b@example.com", "30", "Bath"]]
        assert ["orders", "FOREIGN KEY", "user_id", "users.id"] in rows(e, "SHOW CONSTRAINTS FROM orders")
        refused(e, "INSERT INTO users (id, email) VALUES (12, 'a@example.com')", "UNIQUE constraint failed: users.email")
        refused(e, "DELETE FROM users WHERE id = 1", "FOREIGN KEY constraint failed")
        e.close()
        proc = run(path, "backup", snap)
        assert proc.returncode != 0 and "already exists" in proc.stderr, (proc.returncode, proc.stderr)
        same_as_sqlite(cmd, Path(tmp))
    print("all passed")


if __name__ == "__main__":
    main()
