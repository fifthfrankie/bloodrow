"""Swaps Parquet files with PyArrow and DuckDB, both ways, and checks every value.

  uv run --no-project --with pyarrow --with duckdb python tests/check_parquet.py [ENGINE]     (needs ./build.sh first)
"""
import datetime, decimal, random, subprocess, sys, tempfile
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

ENGINE = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parent.parent / "bloodrow")
tmp = tempfile.TemporaryDirectory()
D = Path(tmp.name)
count = iter(range(10**6))


def fresh(kind):
    return D / f"{next(count)}.{kind}"


def sql(db, *lines):
    p = subprocess.run([ENGINE, db], input="\n".join(lines) + "\n", capture_output=True, text=True, check=True)
    assert "ERR" not in p.stdout, p.stdout[:500]
    return [l[1:].split("\t") for l in p.stdout.split("\n") if l.startswith("=")]


def move(db, way, table, file, ok=True):
    p = subprocess.run([ENGINE, db, way, table, file], capture_output=True, text=True, timeout=60)
    assert p.returncode == (0 if ok else 1), (way, p.returncode, p.stdout, p.stderr)
    return p.stdout + p.stderr


def lit(v):
    return "NULL" if v is None else "'" + v.replace("'", "''") + "'" if isinstance(v, str) else repr(v)


rng = random.Random(1)
N = 230_000  # more than two row groups
rows = [(i, rng.choice([None, rng.randint(-9, 9), -2**63, 2**63 - 1]), None if i % 7 == 0 else rng.uniform(-1e9, 1e9),
         rng.choice([None, "", "Zoë", "it's", f"note {i}"])) for i in range(1, N + 1)]

# Out: both readers get back exactly the rows, the types and the NULLs.
db = fresh("db")
sql(db, "CREATE TABLE t (id INTEGER PRIMARY KEY, a INTEGER, r REAL, s TEXT)", "CREATE TABLE none (x TEXT, y REAL)", "BEGIN",
    *("INSERT INTO t VALUES " + ", ".join(f"({', '.join(map(lit, r))})" for r in rows[i:i + 500]) for i in range(0, N, 500)), "COMMIT")
out = fresh("parquet")
move(db, "export", "t", out)
assert "already exists" in move(db, "export", "t", out, ok=False)
assert "no such table" in move(db, "export", "zzz", fresh("parquet"), ok=False)
names = ["id", "a", "r", "s"]
got = pq.read_table(out)
assert [str(t) for t in got.schema.types] == ["int64", "int64", "double", "string"] and pq.ParquetFile(out).num_row_groups == 3
assert list(zip(*(got[c].to_pylist() for c in names))) == rows
assert duckdb.sql(f"SELECT * FROM '{out}' ORDER BY id").fetchall() == rows
empty = fresh("parquet")
move(db, "export", "none", empty)
assert pq.read_table(empty).num_rows == 0 and duckdb.sql(f"SELECT * FROM '{empty}'").fetchall() == []

# Back in: into a new table, and into one that already has a key and an index.
back = fresh("db")
move(back, "import", "t", out)
want = sql(db, "SELECT * FROM t ORDER BY id")
assert sql(back, "SELECT * FROM t ORDER BY id") == want and len(want) == N
keyed = fresh("db")
sql(keyed, "CREATE TABLE t (s TEXT, extra TEXT, id INTEGER PRIMARY KEY, r REAL, a INTEGER)", "CREATE INDEX i ON t (a)")
move(keyed, "import", "t", out)
assert sql(keyed, "SELECT id, a, r, s FROM t ORDER BY id") == want
assert "already exists" in move(keyed, "import", "t", out, ok=False)  # the same keys again
assert sql(keyed, "SELECT COUNT(*) FROM t") == [[str(N)]]  # and nothing half done

# In from other writers, in every form they commonly use.
some = rows[:5000]
table = pa.table({"id": pa.array([r[0] for r in some], pa.int32()), "a": [r[1] for r in some], "r": pa.array([None if r[2] is None else round(r[2] / 1e6) / 4 for r in some], pa.float32()),
                  "s": [r[3] for r in some], "b": [None if r[0] % 5 == 0 else r[0] % 3 == 0 for r in some], "same": ["x"] * len(some)})
want = [[str(v) if v is not None else r"\N" for v in (r["id"], r["a"])] + [r["s"] if r["s"] is not None else r"\N"] + [r"\N" if r["b"] is None else str(int(r["b"])), "x"] for r in table.to_pylist()]
reals = [r["r"] for r in table.to_pylist()]
for codec in ("none", "snappy", "gzip", "zstd"):
    for words in (True, False):
        for page in ("1.0", "2.0"):
            for nullable in (True, False):
                f, x = fresh("parquet"), fresh("db")
                t = table if nullable else table.select(["id", "same"]).cast(pa.schema([pa.field("id", pa.int32(), False), pa.field("same", pa.string(), False)]))
                pq.write_table(t, f, compression=codec, use_dictionary=words, data_page_version=page, data_page_size=2000, row_group_size=1700)
                move(x, "import", "t", f)
                if nullable:
                    assert sql(x, "SELECT id, a, s, b, same FROM t ORDER BY id") == want, (codec, words, page)
                    assert [None if v == r"\N" else float(v) for v, in sql(x, "SELECT r FROM t ORDER BY id")] == reals
                else:
                    assert sql(x, "SELECT * FROM t ORDER BY id") == [[w[0], "x"] for w in want]
f, x = fresh("parquet"), fresh("db")
duckdb.sql(f"COPY (SELECT range AS id, range % 10 AS d, 'v' || range AS s FROM range(5000)) TO '{f}' (FORMAT parquet)")
move(x, "import", "t", f)
assert sql(x, "SELECT COUNT(*), SUM(id), SUM(d), MAX(s) FROM t") == [["5000", "12497500", "22500", "v999"]]

# What would be misread is refused, and leaves nothing behind.
for name, col in dict(date=[datetime.date(2026, 1, 1)], at=[datetime.datetime(2026, 1, 1)], money=[decimal.Decimal("1.50")], nested=[[1, 2]],
                      deep=[{"x": 1}], raw=[b"\xff\xfe"], nan=[float("nan")], big=pa.array([2**32 - 1], pa.uint32()), **{"two words": [1]}).items():
    f, x = fresh("parquet"), fresh("db")
    pq.write_table(pa.table({name: col}), f)
    move(x, "import", "t", f, ok=False)
    assert sql(x, "SHOW TABLES") == [], name
# A page of nothing but NULLs, in every form.
for codec in ("snappy", "zstd", "gzip", "none"):
    for page in ("1.0", "2.0"):
        f, x = fresh("parquet"), fresh("db")
        pq.write_table(pa.table({"id": [1, 2], "n": pa.array([None, None], pa.string())}), f, compression=codec, data_page_version=page)
        move(x, "import", "t", f)
        assert sql(x, "SELECT * FROM t ORDER BY id") == [["1", r"\N"], ["2", r"\N"]]
small = fresh("parquet")
pq.write_table(table.slice(0, 40), small, compression="snappy")
good, x, bad = small.read_bytes(), fresh("db"), fresh("parquet")
for n in range(400):  # damaged files: any answer but a crash or a hang
    b = bytearray(good)
    b[rng.randrange(len(b)) if n % 2 else rng.randrange(len(b) - 900, len(b))] = rng.randrange(256)
    bad.write_bytes(b if n % 10 else b[:rng.randrange(len(b))])
    p = subprocess.run([ENGINE, x, "import", f"t{n}", bad], capture_output=True, text=True, timeout=20)
    assert p.returncode in (0, 1) and "trap" not in p.stderr, (n, p.returncode, p.stderr)
print("ok")
