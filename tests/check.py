#!/usr/bin/env python3
"""Checks any engine that speaks the bench.py protocol against SQLite.

  check.py [--engine CMD] [--fuzz N] [--kills N]     default engine: the SQLite reference itself
"""
import argparse, random, sys, tempfile, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
import bench


EMPTY = bench.digest([[]])


def ask(e, sql):
    try:
        return bench.digest([e.one(sql)])
    except RuntimeError as err:
        if str(err).startswith("ERR"):
            return "error"
        raise


def fuzz(n):
    """Random but repeatable statements over the core SQL."""
    rng = random.Random(99)
    val = lambda: rng.choice(["NULL", "0", "1", "-3", "7", "42"])
    txt = lambda: rng.choice(["NULL", "''", "'a'", "'ab'", "'it''s'", "'Zed'"])

    def cond(depth=0):
        r = rng.random()
        if depth < 2 and r < .35:
            return f"({cond(depth + 1)} {rng.choice(['AND', 'OR'])} {cond(depth + 1)})"
        if r < .45:
            return f"NOT ({cond(2)})"
        if r < .55:
            return f"{rng.choice('abt')} IS {rng.choice(['', 'NOT '])}NULL"
        if r < .7:
            return f"t {rng.choice(['=', '<', '>=', '<>'])} {txt()}"
        return f"{rng.choice(['id', 'a', 'b', 'a + b', 'a * 2'])} {rng.choice(['=', '<>', '<', '<=', '>', '>='])} {val()}"

    yield "CREATE TABLE f (id INTEGER PRIMARY KEY, a INTEGER, b INTEGER, t TEXT)"
    yield "CREATE INDEX f_a ON f (a)"
    yield "CREATE TABLE g (id INTEGER PRIMARY KEY, k INTEGER, r REAL)"
    for i in range(1, 30):
        yield f"INSERT INTO g VALUES ({i}, {val()}, {val()})"
    for i in range(1, 60):
        yield f"INSERT INTO f VALUES ({i}, {val()}, {val()}, {txt()})"
    for i in range(n):
        r = rng.random()
        if r < .08:
            yield f"INSERT INTO f VALUES ({rng.randint(1, 120)}, {val()}, {val()}, {txt()})"  # may clash
        elif r < .16:
            yield f"UPDATE f SET {rng.choice('ab')} = {rng.choice([val(), 'a + 1', 'b - a'])} WHERE {cond()}"
        elif r < .2:
            yield f"DELETE FROM f WHERE id = {rng.randint(1, 120)}"
        elif r < .35:
            yield f"SELECT a, COUNT(*), COUNT(b), SUM(b), MIN(t), MAX(id) FROM f WHERE {cond()} GROUP BY a ORDER BY a"
        elif r < .4:
            on = rng.choice(["f.a = g.id", "g.k = f.b", "f.a = g.k AND g.id > f.id", "f.id = g.id"])
            yield f"SELECT f.id, g.id, g.r FROM f JOIN g ON {on} WHERE {rng.choice(['f.a', 'g.k', 'g.r', 'f.id'])} {rng.choice(['<', '=', '>='])} {val()} ORDER BY f.id, g.id"
        elif r < .5:
            yield f"SELECT COUNT(*), SUM(a), AVG(b), MIN(a), MAX(t) FROM f WHERE {cond()}"
        else:
            yield f"SELECT id, a, b, t FROM f WHERE {cond()} ORDER BY {rng.choice(['id', 'a, id', 't DESC, id', 'b DESC, id DESC'])} LIMIT {rng.randint(0, 30)}"


def big():
    """Enough rows, with many ties, for LIMIT to trim and for joins to build a lookup."""
    rng = random.Random(3)
    yield "CREATE TABLE p (id INTEGER PRIMARY KEY, k INTEGER, r REAL, t TEXT)"
    yield "CREATE TABLE q (id INTEGER PRIMARY KEY, k INTEGER, r REAL, t TEXT)"
    for table, n in (("p", 6000), ("q", 400)):
        rows = [f"({i}, {rng.choice(['NULL', rng.randint(0, 50)])}, {rng.randint(0, 40) / 4}, 'v{rng.randint(0, 60)}')" for i in range(1, n + 1)]
        yield f"INSERT INTO {table} VALUES " + ", ".join(rows)
    for order in ("k, id", "k DESC, id", "t DESC, r, id DESC", "id", "id DESC", "r * -1, id", "k IS NULL, t, id"):
        for limit in (0, 1, 10, 999, 1000, 2500, 9000):
            yield f"SELECT id, k, t FROM p ORDER BY {order} LIMIT {limit}"
    for on in ("p.k = q.k", "q.t = p.t", "p.r = q.k", "p.k = q.r AND q.id > 200", "p.k + 1 = q.k AND p.t = q.t", "p.k = q.k AND q.id = p.id"):
        yield f"SELECT p.id, q.id FROM p JOIN q ON {on} WHERE p.id < 500 ORDER BY p.id, q.id"
        yield f"SELECT COUNT(*), SUM(p.id), SUM(q.id) FROM p JOIN q ON {on}"


def everyday(n):
    """Random statements over the newer SQL and the quick ways to reach rows, on tables big enough to use them."""
    rng = random.Random(17)
    yield "CREATE TABLE IF NOT EXISTS p (id INTEGER PRIMARY KEY, k INTEGER, r REAL, t TEXT)"
    yield "CREATE TABLE q (id INTEGER PRIMARY KEY, k INTEGER, t TEXT)"
    yield "CREATE INDEX p_k ON p (k)"
    yield "CREATE INDEX p_t ON p (t)"
    yield "CREATE INDEX p_r ON p (r)"
    row = lambda i: f"({i}, {rng.choice(['NULL', rng.randint(0, 300)])}, {rng.choice(['NULL', rng.randint(-400, 400) / 4])}, {rng.choice(['NULL', repr('v%d' % rng.randint(0, 200))])})"
    yield "INSERT INTO p VALUES " + ", ".join(row(i * 3 - 900) for i in range(3000))
    yield "INSERT INTO q VALUES " + ", ".join(f"({i}, {rng.randint(0, 300)}, 'v{rng.randint(0, 200)}')" for i in range(1, 400))
    yield "INSERT INTO p VALUES (90001, 1, 0.0, 'z'), (90002, 1, -0.0, 'z')"
    yield "SELECT COUNT(DISTINCT r), COUNT(DISTINCT -r) FROM p"
    yield "SELECT COUNT(*) FROM p WHERE r = 0"
    num = lambda: rng.choice(["NULL", "2.5", "0", "-1"]) if rng.random() < .1 else str(rng.randint(-10, 310))
    txt = lambda: "NULL" if rng.random() < .05 else f"'v{rng.randint(0, 220)}'"
    key = lambda: str(rng.randint(-1000, 8200))

    def term(x=""):
        c = rng.choice(["id", "id", "k", "k", "r", "t"])
        v = {"id": key, "t": txt}.get(c, num)
        near = lambda: (a := rng.randint(-10, 300), a + rng.randint(-2, 12))
        kind = rng.randint(0, 6)
        if kind == 0:
            return f"{x}{c} {rng.choice(['', 'NOT '])}IN ({', '.join(v() for _ in range(rng.randint(1, 5)))})"
        if kind == 1 and c != "t":
            return f"{x}{c} {rng.choice(['', '', 'NOT '])}BETWEEN {near()[0]} AND {near()[1]}"
        if kind == 2 and c != "t":
            a, b = near()
            return f"({x}{c} {rng.choice(['>', '>='])} {a} AND {b} {rng.choice(['>', '>='])} {x}{c})"
        if kind == 3:
            return f"({x}{c} = {v()} OR {x}{c} = {v()})"
        if kind == 4:
            return f"{x}k % {rng.choice([7, -5, 0])} = {rng.randint(-2, 6)}"
        return f"{x}{c} {rng.choice(['=', '=', '<', '>', '<=', '>='])} {v()}"

    cond = lambda x="": f" {rng.choice(['AND', 'AND', 'OR'])} ".join(term(x) for _ in range(rng.randint(1, 3)))
    page = lambda: f"LIMIT {rng.randint(0, 40)}" + rng.choice(["", f" OFFSET {rng.randint(0, 60)}"])
    for i in range(n):
        r = rng.random()
        if r < .04:
            yield f"INSERT INTO p VALUES {row(key())}"
        elif r < .08:
            yield f"UPDATE p SET {rng.choice(['k = k + 1', 'r = NULL', 't = NULL', 'id = id + 20000'])} WHERE ({cond()}) AND id < 8200"
        elif r < .1:
            yield f"DELETE FROM p WHERE id = {key()} OR k = {num()}"
        elif r < .11:
            yield from ("BEGIN", rng.choice(["DROP TABLE p", "DROP TABLE q", "DROP TABLE IF EXISTS q", "DROP TABLE zz"]), "SELECT COUNT(*) FROM q", "CREATE TABLE q (id INTEGER)",
                        "ROLLBACK", "SELECT COUNT(*), MAX(id) FROM p", "SELECT COUNT(*) FROM q WHERE k > 100")
        elif r < .16:
            yield f"SELECT {rng.choice(['COUNT(*)', 'MAX(id)', 'MIN(id), COUNT(*)', 'COUNT(id), MAX(id), SUM(k)', 'COUNT(DISTINCT id), COUNT(r)'])} FROM p"
        elif r < .3:
            yield f"SELECT * FROM p WHERE {cond()} ORDER BY id{rng.choice(['', ' DESC', ' DESC, k'])} {page()}"
        elif r < .4:
            yield f"SELECT id FROM p WHERE {cond()} ORDER BY id{rng.choice(['', ' DESC'])}"
        elif r < .5:
            c = rng.choice(["k", "t", "k % 5", "r"])
            yield f"SELECT DISTINCT {c} AS x FROM p WHERE {cond()} ORDER BY {rng.choice(['x', '1', c + ' DESC'])} {rng.choice(['', page()])}"
        elif r < .65:
            c = rng.choice(["k", "t", "k % 5"])
            have = rng.choice(["COUNT(*) > 2", "n > 3 AND COUNT(r) < 9", "MAX(id) - MIN(id) > 500", "SUM(k) IS NULL", "x IN ('v7', 'v8', NULL)" if c == "t" else "x IN (1, 2, 3)", "NOT n BETWEEN 2 AND 12"])
            yield f"SELECT {c} AS x, COUNT(*) AS n, COUNT(DISTINCT t), SUM(DISTINCT k) s FROM p WHERE {cond()} GROUP BY {rng.choice(['x', c])} HAVING {have} ORDER BY {rng.choice(['n DESC, x', 'x', 's, 1', '2, x DESC'])} {rng.choice(['', page()])}"
        elif r < .7:
            yield f"SELECT COUNT(*) FROM p WHERE {cond()} HAVING COUNT(*) > {rng.randint(0, 9)}"
        elif r < .9:
            on = rng.choice(["a.k = b.k", "b.id = a.k", "a.t = b.t AND b.k > 20", "b.t = a.t", "a.id = b.id"])
            side = rng.choice(["a", "b"])
            where = rng.choice([f"{side}.id = {rng.randint(0, 400)}", f"{side}.k IN ({num()}, {num()})", cond("a."), f"b.id = {rng.randint(0, 400)} AND {cond('a.')}"])
            yield f"SELECT a.id AS i, b.id AS j, b.t FROM p {rng.choice(['', 'AS '])}a {rng.choice(['', 'INNER '])}JOIN q b ON {on} WHERE {where} ORDER BY {rng.choice(['i, j', 'j, i', 'a.id DESC, b.id', 'b.id DESC, i'])} {page()}"
        elif r < .95:
            yield f"SELECT b.k, COUNT(*), SUM(a.id) FROM p a JOIN q b ON a.k = b.id WHERE b.id = {rng.randint(0, 300)} GROUP BY b.k HAVING b.k > {num()} ORDER BY b.k"
            yield f"SELECT DISTINCT k IN (1, 2, NULL) AS x FROM p WHERE {cond()} ORDER BY x"
            yield f"SELECT k IN (5, 7), SUM(k / 2), SUM(k / 2.0) FROM p WHERE {cond()} GROUP BY k IN (5, 7) ORDER BY 1"
        else:
            yield f"SELECT x.id, y.id FROM q x JOIN q y ON x.k = y.k WHERE x.id < y.id AND y.id = {rng.randint(1, 400)} ORDER BY x.id"


def reports(n):
    """Random joins of up to four tables, some LEFT, with CASE, ROUND and SUBSTR."""
    rng = random.Random(23)
    pick = rng.choice
    yield "CREATE TABLE a (id INTEGER PRIMARY KEY, k INTEGER, r REAL, t TEXT)"
    yield "CREATE TABLE b (id INTEGER PRIMARY KEY, k INTEGER, r REAL, t TEXT)"
    yield "CREATE TABLE c (id INTEGER PRIMARY KEY, k INTEGER, r REAL, t TEXT)"
    yield "CREATE TABLE none (id INTEGER PRIMARY KEY, k INTEGER, r REAL, t TEXT)"
    yield "CREATE INDEX b_k ON b (k)"
    words = ["''", "'a'", "'zoë'", "'naïve café'", "'日本語'", "'abcdefgh'", "NULL"]
    for table, rows in (("a", 120), ("b", 60), ("c", 40)):
        yield f"INSERT INTO {table} VALUES " + ", ".join(f"({i}, {pick(['NULL', rng.randint(0, 40)])}, {pick(['NULL', rng.randint(-9999, 9999) / 1000, rng.randint(-99, 99) / 8])}, {pick(words)})" for i in range(1, rows + 1))
    small = lambda: str(rng.randint(-3, 45))

    def value(x):
        kind = rng.randint(0, 6)
        if kind == 0:
            return f"ROUND({x}.r{pick(['', ', 0', ', 1', ', 2', ', -1', ', NULL'])})"
        if kind == 1:
            return f"SUBSTR({x}.t, {rng.randint(-9, 9)}{pick(['', f', {rng.randint(-5, 9)}'])})"
        if kind == 2:
            return f"CASE WHEN {x}.k > {small()} THEN {x}.id WHEN {x}.r IS NULL THEN {pick(['NULL', '-1'])} {pick(['', f'ELSE {x}.k '])}END"
        if kind == 3:
            return f"CASE {x}.k % 3 WHEN 0 THEN 'none' WHEN {pick(['1', 'NULL'])} THEN {x}.t ELSE SUBSTR({x}.t, 2) END"
        return f"{x}.{pick(['id', 'k', 'r', 't'])}"

    def test(x):
        return pick([f"{x}.k {pick(['=', '<', '>='])} {small()}", f"{x}.id = {small()}", f"{x}.k IS {pick(['', 'NOT '])}NULL", f"{x}.t IS NULL", f"{x}.k IN ({small()}, {small()}, {small()})",
                     f"CASE WHEN {x}.r > 0 THEN {x}.k > 9 ELSE 1 END", f"ROUND({x}.r) > {rng.randint(-5, 5)}"])

    yield "CREATE TABLE big (id INTEGER PRIMARY KEY, k INTEGER)"
    yield "INSERT INTO big VALUES (900, 9223372036854775807)"
    yield "SELECT big.id FROM big JOIN a ON big.id = a.id WHERE big.k + 1 > 0"  # no row joins, so nothing overflows
    yield "SELECT ROUND(1e-25, 25), ROUND(9007199254740993.5, 1), ROUND(0.5), ROUND(-0.5) FROM big"
    for i in range(n):
        names, text = ["w"], pick(["a", "a", "b"]) + " w"
        for name in "xyz"[:pick([0, 1, 1, 2, 2, 3])]:
            other = pick(names)
            on = pick([f"{name}.id = {other}.k", f"{name}.k = {other}.k", f"{other}.id = {name}.k", f"{name}.id = {other}.id"])
            if rng.random() < .3:
                on += f" {pick(['AND', 'AND', 'OR'])} {test(pick([name, other]))}"
            text += f" {pick(['JOIN', 'INNER JOIN', 'LEFT JOIN', 'LEFT OUTER JOIN'])} {pick(['a', 'b', 'c', 'c', 'none' if rng.random() < .2 else 'b'])} {name} ON {on}"
            names.append(name)
        where = f" WHERE {test(pick(names))}" + f" {pick(['AND', 'OR'])} {test(pick(names))}" * rng.randint(0, 1) if rng.random() < .7 else ""
        ids = ", ".join(f"{x}.id" for x in names)
        if rng.random() < .65:
            yield f"SELECT {pick(['*', ids + ', ' + value(pick(names)), ids + ', ' + value(pick(names))])} FROM {text}{where} ORDER BY {pick([ids, ids, 'w.id DESC' + ''.join(f', {x}.id' for x in names[1:])])} LIMIT {rng.randint(1, 300)}"
        else:
            v, u = value(pick(names)), pick(names)
            yield f"SELECT {v} AS v, COUNT(*), COUNT({u}.id), SUM(CASE WHEN {test(u)} THEN 1 ELSE 0 END) FROM {text}{where} GROUP BY v ORDER BY v"


def nested(n):
    """Random subqueries, WITH, UNION and window functions, inside one another."""
    rng = random.Random(31)
    pick = rng.choice
    words = ["''", "'a'", "'b'", "'zoë'", "NULL"]
    for table, rows in (("a", 90), ("b", 40)):
        yield f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, k INTEGER, r REAL, t TEXT)"
        yield f"INSERT INTO {table} VALUES " + ", ".join(f"({i}, {pick(['NULL', rng.randint(0, 12)])}, {pick(['NULL', rng.randint(-40, 40) / 4])}, {pick(words)})" for i in range(1, rows + 1))
    yield "CREATE INDEX a_k ON a (k)"
    yield "CREATE TABLE none (id INTEGER PRIMARY KEY, k INTEGER, r REAL, t TEXT)"
    num = lambda: str(rng.randint(-2, 14))
    yield "SELECT DISTINCT k, RANK() OVER (ORDER BY k) FROM a ORDER BY k"
    yield "SELECT DISTINCT *, RANK() OVER (ORDER BY k) FROM a ORDER BY k, id"
    yield "SELECT DISTINCT a.k, RANK() OVER (ORDER BY k) FROM a ORDER BY k"
    yield "SELECT DISTINCT RANK() OVER (ORDER BY k) FROM a ORDER BY RANK() OVER (ORDER BY a.k)"
    yield "SELECT id, ROW_NUMBER() OVER (ORDER BY id) IN (SELECT k FROM b) FROM a ORDER BY id"
    yield "SELECT CASE WHEN id > 1 THEN RANK() OVER (ORDER BY id) ELSE id * 9223372036854775807 END FROM a ORDER BY id"
    yield "SELECT k % 3, k % 3 + RANK() OVER (ORDER BY a.k % 3), SUM(COUNT(*)) OVER () FROM a GROUP BY a.k % 3 ORDER BY k % 3"
    for x, y in (("id, k AS v", "id + 90, t"), ("id + 90, t AS v", "id, k")):
        yield f"SELECT x.id FROM (SELECT {x} FROM a UNION ALL SELECT {y} FROM a) x JOIN b ON x.id = b.id WHERE x.v > 0 ORDER BY x.id"
    yield "SELECT *, ROW_NUMBER() OVER (ORDER BY id) AS n FROM a ORDER BY n DESC"
    yield "SELECT b.*, a.id FROM a JOIN b ON a.id = b.id ORDER BY a.id"
    yield "SELECT COUNT(*) FROM (SELECT ROW_NUMBER() OVER () FROM a)"
    yield "SELECT id FROM a WHERE k NOT IN (SELECT k FROM b) ORDER BY id"
    yield "SELECT id FROM a WHERE k NOT IN (SELECT k FROM none) ORDER BY id"
    yield "SELECT LAG(id, 9223372036854775807, 0) OVER (ORDER BY id) FROM a ORDER BY id"

    def test(depth):
        kind = rng.randint(0, 9)
        if depth and kind < 5:
            return [f"k {pick(['=', '<', '>='])} (SELECT {pick(['MAX(k)', 'MIN(id)', 'COUNT(*)', 'AVG(r)'])} FROM {source(depth - 1)})",
                    f"{pick(['id', 'k'])} {pick(['', 'NOT '])}IN (SELECT {pick(['id', 'k'])} FROM {source(depth - 1)} WHERE {test(depth - 1)})",
                    f"t {pick(['', 'NOT '])}IN (SELECT t FROM {source(depth - 1)} WHERE {test(depth - 1)})",
                    f"{pick(['', 'NOT '])}EXISTS (SELECT * FROM {source(depth - 1)} WHERE {test(depth - 1)})",
                    f"id = (SELECT id FROM {source(depth - 1)} WHERE {test(depth - 1)} ORDER BY id DESC, k, r, t LIMIT 1)"][kind]
        return pick([f"k {pick(['=', '<', '>='])} {num()}", f"id < {rng.randint(0, 90)}", "r IS NULL", "k IS NOT NULL", f"t = {pick(words)}", f"r > {num()}"])

    def windows(names):
        by = pick(["", "PARTITION BY k ", "PARTITION BY t ", "PARTITION BY k, t "])
        whole = f"({by}ORDER BY {pick(['id', 'r DESC, id', 't, id DESC'])}, k, r, t)"
        some = f"({by}{pick(['', 'ORDER BY k', 'ORDER BY r DESC', 'ORDER BY t, k'])})"
        return pick([f"ROW_NUMBER() OVER {whole}", f"{pick(['RANK', 'DENSE_RANK'])}() OVER {some}", f"{pick(['SUM(k)', 'COUNT(*)', 'COUNT(r)', 'AVG(k)', 'MIN(r)', 'MAX(t)', 'SUM(r)'])} OVER {some}",
                     f"{pick(['LAG', 'LEAD'])}({pick(['id', 'k, 2', 'id, 1, -1', 't, 3', 'r, 0'])}) OVER {whole}", f"id * 100 + RANK() OVER {some}"])

    def query(depth, names="id, k, r, t"):
        """A SELECT of four columns that act as id, k, r and t."""
        kind = rng.randint(0, 5)
        where = f" WHERE {test(depth)}" if rng.random() < .6 else ""
        if kind == 0 and depth:
            return f"{query(depth - 1)} {pick(['UNION', 'UNION ALL', 'EXCEPT', 'INTERSECT'])} {query(depth - 1)}"
        if kind == 1:
            return f"SELECT MIN(id) AS id, k, SUM(r) AS r, MAX(t) AS t FROM {source(depth)}{where} GROUP BY k"
        if kind == 2:
            return f"SELECT id, {windows(names)} AS k, r, t FROM {source(depth)}{where}".replace("MAX(t) OVER", "COUNT(t) OVER").replace("(t, 3)", "(k, 3)")
        if kind == 3:
            return f"SELECT DISTINCT k AS id, k, r, t FROM {source(depth)}{where}"
        return f"SELECT {pick(['*', 'id, k, r, t', 'id, k + 1 AS k, r, t'])} FROM {source(depth)}{where}"

    def source(depth):
        if not depth or rng.random() < .3:
            return pick(["a", "a", "b", "none"])
        return f"({query(depth - 1)})"

    for i in range(n):
        order = f" ORDER BY {pick(['1, 2, 3, 4', 'id DESC, k, r, t', '4, 3, 2 DESC, 1'])}" + f" LIMIT {rng.randint(0, 40)}" * rng.randint(0, 1)
        kind = rng.randint(0, 5)
        if kind == 0:
            yield f"WITH x AS ({query(2)}), y(id, k, r, t) AS ({query(1).replace('FROM a', 'FROM x')}) SELECT * FROM {pick(['x', 'y'])} {pick(['', 'UNION SELECT * FROM x', 'EXCEPT SELECT * FROM y'])}{order}"
        elif kind == 1:
            yield f"SELECT p.id, p.k, q.r, q.t FROM ({query(2)}) p {pick(['JOIN', 'LEFT JOIN'])} ({query(1)}) q ON p.id = q.{pick(['id', 'k'])} ORDER BY 1, 2, 3, 4"
        elif kind == 2:
            yield f"SELECT t, COUNT(*) AS n, RANK() OVER (ORDER BY COUNT(*) DESC), SUM(SUM(k)) OVER (ORDER BY t), MAX(r) FROM {source(2)} GROUP BY t HAVING COUNT(*) > {rng.randint(0, 3)} ORDER BY n, t"
        elif kind == 3:
            yield f"SELECT id, k, r, t, {windows('')}, {windows('')} FROM {source(2)} ORDER BY 1, 2, 3, 4, 5, 6"
        else:
            yield query(3) + order
    yield "UPDATE b SET k = (SELECT MAX(k) FROM a), r = (SELECT r FROM none) WHERE id IN (SELECT k FROM a)"
    yield "DELETE FROM a WHERE k > (SELECT AVG(k) FROM a)"
    yield "INSERT INTO b VALUES (100, (SELECT COUNT(*) FROM a), NULL, 'x')"
    yield "SELECT * FROM a ORDER BY id"
    yield "SELECT * FROM b ORDER BY id"


def check_sql(cmd, n):
    fixed = [s for s in (Path(__file__).parent / "cases.sql").read_text().splitlines() if s and not s.startswith("--")]
    bad = 0
    with tempfile.TemporaryDirectory() as d:
        for label, sqls in (("cases", fixed), ("big", list(big())), ("fuzz", list(fuzz(n))), ("everyday", list(everyday(n // 4))), ("reports", list(reports(n // 8))), ("nested", list(nested(n // 8)))):
            (Path(d) / label / "ref").mkdir(parents=True)
            (Path(d) / label / "eng").mkdir()
            a, b = bench.Engine(bench.reference(), Path(d) / label / "ref/db"), bench.Engine(cmd, Path(d) / label / "eng/db")
            answered = 0
            for s in sqls:
                want, got = ask(a, s), ask(b, s)
                answered += want not in ("error", EMPTY)
                if want != got:
                    bad += 1
                    if bad <= 10:
                        print(f"  MISMATCH {s}\n    sqlite {want}, engine {got}")
            a.close(), b.close()
            print(f"{label}: {len(sqls)} statements, {answered} returned rows")
    return bad


def check_crash(cmd, kills):
    """kill -9 mid-write, reopen: every acknowledged transaction is there, and none is half there."""
    rng, bad = random.Random(5), 0
    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "db"
        e = bench.Engine(cmd, db)
        e.one("CREATE TABLE c (id INTEGER PRIMARY KEY, half INTEGER)")
        acked, sent = 0, 0  # transactions
        for k in range(kills):
            stop = time.perf_counter() + rng.uniform(.005, .08)
            while time.perf_counter() < stop:
                sent = acked + 1
                e.batch(["BEGIN", f"INSERT INTO c VALUES ({2 * sent}, 0)", f"INSERT INTO c VALUES ({2 * sent + 1}, 1)", "COMMIT"])
                acked = sent
            sent = acked + 1  # one more, killed before its reply is read
            e.p.stdin.write(f"BEGIN\nINSERT INTO c VALUES ({2 * sent}, 0)\nINSERT INTO c VALUES ({2 * sent + 1}, 1)\nCOMMIT\n".encode())
            e.p.stdin.flush()
            time.sleep(rng.uniform(0, .006))
            e.kill()
            e = bench.Engine(cmd, db)
            ids = [int(r) for r in e.one("SELECT id FROM c ORDER BY id")]
            found = len(ids) // 2
            if ids != list(range(2, 2 * found + 2)) or found not in (acked, sent):
                bad += 1
                print(f"  LOST OR TORN after kill {k + 1}: {acked} acknowledged, {len(ids)} rows found")
                break
            acked = found
        e.close()
    print(f"crash: {kills} kills, {acked} transactions acknowledged")
    return bad


def check_file(cmd):
    """Packing on close replaces the file: its permissions stay, and a link still leads to the one real file."""
    with tempfile.TemporaryDirectory() as d:
        real, link = Path(d) / "real/x.db", Path(d) / "link.db"
        real.parent.mkdir()
        bench.Engine(cmd, real).close()
        real.chmod(0o640)
        link.symlink_to(real)
        e = bench.Engine(cmd, link)
        e.batch(["CREATE TABLE t (id INTEGER PRIMARY KEY)", "INSERT INTO t VALUES " + ", ".join(f"({i})" for i in range(3000))])
        e.close()
        e = bench.Engine(cmd, real)
        rows = [int(r) for r in e.one("SELECT COUNT(*) FROM t")]
        e.close()
        ok = rows == [3000] and link.is_symlink() and real.stat().st_mode & 0o777 == 0o640
    print("file: links and permissions", "kept" if ok else "LOST")
    return not ok


def check_drop(cmd):
    """A dropped table stays dropped, and the tables after it keep their rows, after a kill and after packing."""
    with tempfile.TemporaryDirectory() as d:
        e = bench.Engine(cmd, Path(d) / "db")
        e.batch([f"CREATE TABLE {t} (id INTEGER PRIMARY KEY, k INTEGER)" for t in "abc"] + ["CREATE INDEX c_k ON c (k)", "INSERT INTO a VALUES (1, 1)", "INSERT INTO c VALUES (2, 2)",
                 "DROP TABLE a", "INSERT INTO c VALUES (3, 2)", "BEGIN", "DROP TABLE b", "INSERT INTO c VALUES (4, 2)", "ROLLBACK", "CREATE TABLE a (id INTEGER PRIMARY KEY)", "INSERT INTO b VALUES (5, 5)"])
        e.kill()
        ok = True
        for again in range(3):
            e = bench.Engine(cmd, Path(d) / "db")
            ok &= [e.one("SELECT id FROM a"), e.one("SELECT id FROM b"), e.one("SELECT id FROM c WHERE k = 2 ORDER BY id")] == [[], [b"5"], [b"2", b"3"]]
            if again == 0:
                e.batch(["CREATE TABLE z (id INTEGER PRIMARY KEY)", "INSERT INTO z VALUES " + ", ".join(f"({i})" for i in range(3000)), "DROP TABLE z"])  # enough to pack
            e.close()
    print("drop:", "tables stayed dropped" if ok else "WRONG after reopening")
    return not ok


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--engine")
    ap.add_argument("--fuzz", type=int, default=2000)
    ap.add_argument("--kills", type=int, default=25)
    a = ap.parse_args()
    cmd = a.engine or bench.reference()
    bad = check_sql(cmd, a.fuzz) + check_crash(cmd, a.kills) + check_file(cmd) + check_drop(cmd)
    print("FAILED" if bad else "all passed")
    sys.exit(bool(bad))
