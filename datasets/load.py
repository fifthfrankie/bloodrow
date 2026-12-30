#!/usr/bin/env python3
"""Download public datasets and load them into one Bloodrow database (and a SQLite twin to check answers).

uv run --no-project --with duckdb python datasets/load.py
"""
import sqlite3, subprocess, sys, urllib.request
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / "bloodrow"
DATA = HERE / "data"
RAW = DATA / "raw"
DB, TWIN = DATA / "datasets.db", DATA / "datasets.sqlite"

FLIGHTS = "https://vincentarelbundock.github.io/Rdatasets/csv/nycflights13/"
FILES = {
    "penguins.csv": "https://raw.githubusercontent.com/allisonhorst/palmerpenguins/main/inst/extdata/penguins.csv",
    "co2.csv": "https://raw.githubusercontent.com/owid/co2-data/master/owid-co2-data.csv",
    **{f"{n}.csv": f"{FLIGHTS}{n}.csv" for n in ("flights", "airlines", "airports", "planes", "weather")},
    "taxi.parquet": "https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_2024-01.parquet",
}


def quoted(path):
    return "'" + str(path).replace("'", "''") + "'"


def csv(name):
    return f"read_csv({quoted(RAW / name)}, nullstr=['NA', ''], sample_size=-1)"


# table -> the SELECT that produces it. Every third taxi trip: all 3 million would need several gigabytes of memory.
TABLES = {
    "penguins": f"SELECT * FROM {csv('penguins.csv')}",
    **{n: f"SELECT * EXCLUDE (rownames) FROM {csv(n + '.csv')}"
       for n in ("flights", "airlines", "airports", "planes", "weather")},
    "co2": f"SELECT * FROM {csv('co2.csv')}",
    "taxi": f"SELECT * FROM read_parquet({quoted(RAW / 'taxi.parquet')}) WHERE file_row_number % 3 = 0",
}


def plain(kind):
    """Bloodrow holds only integers, reals and text."""
    if kind in ("BOOLEAN", "TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT"):
        return "BIGINT", "INTEGER"
    if kind in ("FLOAT", "DOUBLE") or kind.startswith("DECIMAL"):
        return "DOUBLE", "REAL"
    return "VARCHAR", "TEXT"


def download():
    RAW.mkdir(parents=True, exist_ok=True)
    for name, url in FILES.items():
        if not (RAW / name).exists():
            print(f"downloading {name}", flush=True)
            part = RAW / (name + ".part")
            urllib.request.urlretrieve(url, part)
            part.rename(RAW / name)


def locked(db):
    """True if another program (the GUI) has the database open. A damaged file is simply rebuilt."""
    if not db.exists():
        return False
    r = subprocess.run([ENGINE, db], input=b"", capture_output=True)
    return b"another process" in r.stderr


def main():
    if not ENGINE.exists():
        sys.exit("no engine yet: run ./build.sh first")
    DATA.mkdir(exist_ok=True)
    if locked(DB):
        sys.exit("the datasets are open elsewhere: stop the GUI first")
    download()
    # Built beside the old pair and swapped in at the end, so a failed load leaves the old one usable.
    db, sqlite = DB.with_name("new.db"), TWIN.with_name("new.sqlite")
    for f in (db, sqlite):
        f.unlink(missing_ok=True)
    duck, twin = duckdb.connect(), sqlite3.connect(sqlite)
    for table, select in TABLES.items():
        cols = [(name, *plain(str(kind))) for name, kind, *_ in duck.execute(f"DESCRIBE {select}").fetchall()]
        casts = [f'CASE WHEN isfinite("{n}"::DOUBLE) THEN "{n}"::DOUBLE END AS "{n}"' if d == "DOUBLE"
                 else f'"{n}"::{d} AS "{n}"' for n, d, _ in cols]
        duck.execute(f"CREATE TABLE {table} AS SELECT {', '.join(casts)} FROM ({select})")
        parquet = DATA / f"{table}.parquet"
        duck.execute(f"COPY {table} TO {quoted(parquet)} (FORMAT parquet)")
        subprocess.run([ENGINE, db, "import", table, parquet], check=True)
        parquet.unlink()
        twin.execute(f"CREATE TABLE {table} ({', '.join(f'{n} {t}' for n, _, t in cols)})")
        rows = duck.execute(f"SELECT * FROM {table}")
        while batch := rows.fetchmany(50_000):
            twin.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(cols))})", batch)
        twin.commit()
    twin.close()
    if locked(DB):
        sys.exit("the GUI opened the datasets while loading: stop it and run this again")
    db.replace(DB)
    sqlite.replace(TWIN)
    (DATA / ".new.db.lock").unlink(missing_ok=True)
    print(f"\nready: python3 site/server.py {DB.relative_to(HERE.parent)}")


if __name__ == "__main__":
    main()
