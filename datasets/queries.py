#!/usr/bin/env python3
"""Ask the loaded datasets questions; check each answer against SQLite and time both.

python3 datasets/queries.py   (after datasets/load.py)
"""
import math, statistics, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "bench"), str(HERE.parent / "site")]
from bench import Engine, reference  # noqa: E402
from server import decode  # noqa: E402

DB, TWIN = HERE / "data/datasets.db", HERE / "data/datasets.sqlite"

# (question, SQL). Ties are broken in ORDER BY, so both engines must give the same rows in the same order.
WORKS = [
    ("Penguins: how heavy is each species?",
     "SELECT species, COUNT(*), AVG(body_mass_g) FROM penguins GROUP BY species ORDER BY species"),
    ("Flights: busiest airlines and their average delay",
     "SELECT airlines.name, COUNT(*), AVG(flights.arr_delay) FROM flights JOIN airlines ON flights.carrier = airlines.carrier "
     "GROUP BY airlines.name ORDER BY COUNT(*) DESC, airlines.name LIMIT 8"),
    ("Flights: top destinations",
     "SELECT airports.name, COUNT(*) FROM flights JOIN airports ON flights.dest = airports.faa "
     "GROUP BY airports.name ORDER BY COUNT(*) DESC, airports.name LIMIT 8"),
    ("Flights: worst months for departure delay",
     "SELECT month, AVG(dep_delay), MAX(dep_delay) FROM flights GROUP BY month ORDER BY AVG(dep_delay) DESC LIMIT 5"),
    ("Weather: windiest hours",
     "SELECT origin, time_hour, wind_speed FROM weather WHERE wind_speed IS NOT NULL ORDER BY wind_speed DESC, time_hour, origin LIMIT 5"),
    ("Planes: oldest still flying",
     "SELECT tailnum, year, manufacturer, model FROM planes WHERE year IS NOT NULL ORDER BY year, tailnum LIMIT 5"),
    ("CO2: biggest emitters in 2022",
     "SELECT country, co2, co2_per_capita FROM co2 WHERE year = 2022 AND iso_code IS NOT NULL ORDER BY co2 DESC, country LIMIT 8"),
    ("CO2: the UK since 2015",
     "SELECT year, co2, co2_per_capita FROM co2 WHERE country = 'United Kingdom' AND year >= 2015 ORDER BY year"),
    ("Taxi: takings by payment type",
     "SELECT payment_type, COUNT(*), SUM(total_amount), AVG(tip_amount) FROM taxi GROUP BY payment_type ORDER BY payment_type"),
    ("Taxi: New Year's Day trips",
     "SELECT COUNT(*), AVG(trip_distance) FROM taxi WHERE tpep_pickup_datetime LIKE '2024-01-01%'"),
    ("Taxi: dearest trips",
     "SELECT tpep_pickup_datetime, trip_distance, total_amount FROM taxi ORDER BY total_amount DESC, tpep_pickup_datetime LIMIT 5"),
    ("Taxi: tip as a share of fare, by passenger count",
     "SELECT passenger_count, SUM(tip_amount) / SUM(fare_amount) * 100 FROM taxi WHERE fare_amount > 0 "
     "GROUP BY passenger_count ORDER BY passenger_count"),
]

# Everyday SQL to probe. Whatever Bloodrow refuses is a gap; whatever it starts accepting shows up by itself.
PROBES = [
    ("Rename a column (AS)", "SELECT COUNT(*) AS n FROM flights"),
    ("Short table names", "SELECT f.carrier FROM flights f ORDER BY f.carrier LIMIT 3"),
    ("HAVING", "SELECT carrier, COUNT(*) FROM flights GROUP BY carrier HAVING COUNT(*) > 40000 ORDER BY carrier"),
    ("DISTINCT", "SELECT DISTINCT origin FROM flights ORDER BY origin"),
    ("COUNT(DISTINCT)", "SELECT COUNT(DISTINCT dest) FROM flights"),
    ("IN (list)", "SELECT COUNT(*) FROM flights WHERE dest IN ('LAX', 'SFO')"),
    ("BETWEEN", "SELECT COUNT(*) FROM flights WHERE month BETWEEN 6 AND 8"),
    ("CASE", "SELECT SUM(CASE WHEN dep_delay > 0 THEN 1 ELSE 0 END) FROM flights"),
    ("ROUND", "SELECT ROUND(AVG(dep_delay), 1) FROM flights"),
    ("Cut up text (SUBSTR)", "SELECT SUBSTR(time_hour, 1, 7), COUNT(*) FROM weather GROUP BY SUBSTR(time_hour, 1, 7) ORDER BY 1"),
    ("OFFSET", "SELECT name FROM airlines ORDER BY name LIMIT 3 OFFSET 3"),
    ("Two joins",
     "SELECT airlines.name, airports.name FROM flights JOIN airlines ON flights.carrier = airlines.carrier "
     "JOIN airports ON flights.dest = airports.faa ORDER BY airlines.name, airports.name LIMIT 3"),
    ("LEFT JOIN", "SELECT COUNT(*) FROM flights LEFT JOIN planes ON flights.tailnum = planes.tailnum"),
    ("Subquery", "SELECT COUNT(*) FROM flights WHERE arr_delay > (SELECT AVG(arr_delay) FROM flights)"),
    ("WITH", "WITH late AS (SELECT * FROM flights WHERE arr_delay > 60) SELECT COUNT(*) FROM late"),
    ("UNION", "SELECT origin FROM flights UNION SELECT faa FROM airports ORDER BY 1"),
    ("Window function", "SELECT name, ROW_NUMBER() OVER (ORDER BY name) FROM airlines ORDER BY name"),
]


def value(raw):
    text = decode(raw.decode())
    for kind in (int, float):
        try:
            return kind(text)
        except (TypeError, ValueError):
            pass
    return text


def agree(a, b):
    return len(a) == len(b) and all(
        len(x) == len(y) and all(
            math.isclose(p, q, rel_tol=1e-9) if isinstance(p, float) and isinstance(q, (int, float)) else p == q
            for p, q in zip(x, y))
        for x, y in zip(a, b))


def ask(engine, sql, runs=5):
    """Median milliseconds over `runs`, after one warm-up, and the rows."""
    rows, times = engine.one(sql), []
    for _ in range(runs):
        start = time.perf_counter()
        engine.one(sql)
        times.append((time.perf_counter() - start) * 1000)
    return statistics.median(times), [[value(v) for v in row.split(b"\t")] for row in rows]


def main():
    if not DB.exists():
        sys.exit("no datasets yet: run datasets/load.py first")
    if (r := subprocess.run([HERE.parent / "bloodrow", DB], input=b"", capture_output=True)).returncode:
        why = r.stderr.decode().strip()
        sys.exit(why + (" (stop the GUI first)" if "another process" in why else ""))
    start = time.perf_counter()
    ours = Engine(str(HERE.parent / "bloodrow"), DB)
    sizes = [(name.decode(), int(n)) for name, n in (r.split(b"\t") for r in ours.one("SHOW TABLES"))]
    opened = (time.perf_counter() - start) * 1000
    theirs = Engine(reference(), TWIN)

    gaps, wrong = [], 0
    print(f"opened {sum(n for _, n in sizes):,} rows in {opened:,.0f} ms\n")
    print(f"{'Bloodrow':>10} {'SQLite':>10}  question")
    for question, sql in WORKS:
        a, rows = ask(ours, sql)
        b, expected = ask(theirs, sql)
        same = agree(rows, expected)
        wrong += not same
        print(f"{a:8.2f}ms {b:8.2f}ms  {question}{'' if same else '  <-- DIFFERS'}")
    for feature, sql in PROBES:
        try:
            rows = ours.one(sql)
        except RuntimeError as e:
            if not str(e).startswith("ERR "):
                raise  # a crash is not a missing feature
            gaps.append((feature, str(e).removeprefix("ERR ")))
            continue
        same = agree([[value(v) for v in r.split(b"\t")] for r in rows],
                     [[value(v) for v in r.split(b"\t")] for r in theirs.one(sql)])
        wrong += not same
        gaps.append((feature, "works" if same else "DIFFERS from SQLite"))
    ours.close()
    theirs.close()

    print(f"\n{len(WORKS)} questions, {wrong} wrong answers")
    for feature, outcome in gaps:
        print(f"  {feature}: {outcome}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
