"""python3 site/test_server.py  (needs ./build.sh first)"""
import json, tempfile, threading, urllib.error, urllib.request
from pathlib import Path

from links import for_db
from server import ENGINE, ROOT, Db, benchmarks, headers, serve, split

assert split("SELECT 'a;b';\nSELECT\n2;") == ["SELECT 'a;b'", "SELECT 2"]
assert split("-- note; here\nSELECT '--x' -- end") == ["SELECT '--x'"]
assert headers("SELECT DISTINCT a AS x, COUNT(*) FROM t", []) == ["x", "COUNT(*)"]
assert headers("SELECT * FROM t a INNER JOIN u b ON a.i = b.i", [{"name": n, "columns": [{"name": n}]} for n in "tu"]) == ["t", "u"]
assert headers("SELECT CASE WHEN a > 1 THEN 'x, from' ELSE 'y' END, ROUND(b, 2) r, SUBSTR(c, 1, 2) AS s, CASE a WHEN 1 THEN 2 END FROM t", []) == [
    "CASE WHEN a > 1 THEN 'x, from' ELSE 'y' END", "r", "s", "CASE a WHEN 1 THEN 2 END"]
for item in ["a IS NULL", "a IS NOT NULL", "NOT a", "a = 1 AND b", "a OR b", "a LIKE b", "a BETWEEN b AND c"]:
    assert headers(f"SELECT {item} FROM t", []) == [item], (item, headers(f"SELECT {item} FROM t", []))
assert headers("SELECT a AS end, a + 1 total, COUNT(*) n FROM t", []) == ["end", "total", "n"]
two = [{"name": "t", "columns": [{"name": "a"}, {"name": "b"}]}, {"name": "u", "columns": [{"name": "c"}]}]
for sql, want in [("SELECT *, 1 AS one FROM t", ["a", "b", "one"]), ("SELECT a AS order, b AS from, limit, group FROM t", ["order", "from", "limit", "group"]),
                  ("SELECT * FROM (SELECT a FROM t) JOIN (SELECT c FROM u) ON 1 = 1", ["a", "c"]),
                  ("SELECT t.*, 1 AS one FROM t ORDER BY a LIMIT 2", ["a", "b", "one"]),
                  ("SELECT u.*, t.a FROM t JOIN u ON t.a = u.c", ["c", "t.a"]),
                  ("SELECT (SELECT MAX(c) FROM u) top, a FROM t", ["top", "a"]), ("SELECT * FROM (SELECT a AS z FROM t) s", ["z"]),
                  ("WITH w AS (SELECT b FROM t), v (n) AS (SELECT c FROM u) SELECT * FROM w, v", ["b", "n"]),
                  ("SELECT a FROM t UNION SELECT c FROM u", ["a"]), ("SELECT 1 AS x UNION SELECT 2", ["x"])]:
    assert headers(sql, two) == want, (sql, headers(sql, two))
assert headers("SELECT * FROM t LEFT JOIN u ON t.i = u.i JOIN v ON u.i = v.i", [{"name": n, "columns": [{"name": n}]} for n in "tuv"]) == ["t", "u", "v"]
assert headers("SHOW CONSTRAINTS FROM t", []) == ["table", "kind", "column", "detail"]
assert headers("SHOW INDEXES", []) == ["table", "name", "column", "unique"]
assert headers("SHOW STATISTICS FROM t", []) == ["table", "column", "rows", "distinct", "nulls"]

with tempfile.TemporaryDirectory() as tmp:
    db = Db(ENGINE, Path(tmp) / "t.bloodrow")
    server = serve(db, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"

    def post(sql, **headers):
        req = urllib.request.Request(url + "/api/query", json.dumps({"sql": sql}).encode(),
                                     {"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    _, out = post("CREATE TABLE t (id INTEGER PRIMARY KEY, x TEXT, y REAL); CREATE INDEX i ON t (x);"
                  "INSERT INTO t VALUES (1,'a\\b',1.5),(2,NULL,2),(3,'c',3); DELETE FROM t WHERE id = 3;"
                  "UPDATE t SET y = 9 WHERE id = 2; SELECT * FROM t ORDER BY id; SELECT COUNT(*), MAX(y) FROM t")
    assert out[-2]["columns"] == ["id", "x", "y"] and out[-2]["rows"][0][1] == "a\\b" and out[-2]["rows"][1][1] is None, out
    assert out[-1]["columns"] == ["COUNT(*)", "MAX(y)"], out
    assert [r["columns"] for r in post("SHOW TABLES; SHOW COLUMNS FROM t")[1]] == [["name", "rows"], ["name", "type", "key", "indexed"]]
    (t,) = db.schema()
    assert t["rows"] == 2 and t["columns"][0]["key"] and t["columns"][1]["indexed"], t
    _, out = post("SELECT * FROM nope; DELETE FROM t")
    assert len(out) == 1 and "error" in out[0], out  # stops at the first error
    assert post("DELETE FROM t", Origin="http://evil.example")[0] == 403
    assert post("DELETE FROM t", Host="evil.example")[0] == 403
    assert db.schema()[0]["rows"] == 2
    assert post("SELECT 1 FROM t")[1][0]["ms"] >= 0

    # Pages: another MAX_ROWS rows at a time, and only for one read statement.
    def query(sql, **body):
        req = urllib.request.Request(url + "/api/query", json.dumps({"sql": sql, **body}).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    import server as srv  # the module, to lower the page size for the test
    srv.MAX_ROWS = 2
    query("CREATE TABLE p (id INTEGER PRIMARY KEY); INSERT INTO p VALUES (1),(2),(3),(4),(5)")
    _, page = query("SELECT id FROM p ORDER BY id")
    assert page[0]["total"] == 5 and page[0]["rows"] == [["1"], ["2"]], page
    _, page = query("SELECT id FROM p ORDER BY id", start=2)
    assert page[0]["total"] == 5 and page[0]["rows"] == [["3"], ["4"]], page
    _, page = query("SELECT id FROM p ORDER BY id", start=4)
    assert page[0]["rows"] == [["5"]], page
    status, bad = query("DELETE FROM p", start=1)
    assert status == 400 and "one SELECT" in bad["error"], (status, bad)
    assert query("SELECT COUNT(*) FROM p")[1][0]["rows"] == [["5"]]
    srv.MAX_ROWS = 1000

    # Declared links, not guessed from column names.
    assert for_db("real", [{"name": "flights", "columns": [{"name": "dest"}]}, {"name": "airports", "columns": [{"name": "faa"}]}]) == [
        {"from_table": "flights", "from_column": "dest", "to_table": "airports", "to_column": "faa"}]
    assert for_db("real", [{"name": "flights", "columns": [{"name": "dest"}]}]) == []
    with urllib.request.urlopen(url + "/api/links?db=demo") as r:
        assert json.load(r) == []
    # Foreign keys stored in the database feed the schema diagram, with catalogue statements.
    _, out = post("CREATE TABLE parent (id INTEGER PRIMARY KEY);"
                  "CREATE TABLE child (id INTEGER PRIMARY KEY, pid INTEGER REFERENCES parent(id));"
                  "CREATE UNIQUE INDEX child_pid ON child (pid);"
                  "INSERT INTO parent VALUES (1); INSERT INTO child VALUES (10, 1);"
                  "SHOW CONSTRAINTS FROM child; SHOW INDEXES FROM child; SHOW STATISTICS FROM parent")
    assert [r["columns"] for r in out[-3:]] == [
        ["table", "kind", "column", "detail"], ["table", "name", "column", "unique"],
        ["table", "column", "rows", "distinct", "nulls"]], out[-3:]
    assert out[-3]["rows"] == [["child", "PRIMARY KEY", "id", ""],
                               ["child", "FOREIGN KEY", "pid", "parent.id"],
                               ["child", "UNIQUE INDEX", "pid", "child_pid"]], out[-3]
    assert out[-1]["rows"] == [["parent", "id", "1", "1", "0"]], out[-1]
    with urllib.request.urlopen(url + "/api/links?db=demo") as r:
        assert json.load(r) == [{"from_table": "child", "from_column": "pid",
                                 "to_table": "parent", "to_column": "id"}]
    with urllib.request.urlopen(url + "/api/bench") as r:
        assert json.load(r) == benchmarks(ROOT / "bench/results")
    with urllib.request.urlopen(url + "/llms.txt") as r:
        body = r.read().decode()
        assert r.headers["Content-Type"].startswith("text/plain")
        assert "# Bloodrow" in body and "CONSTRAINTS" in body and "## API" in body
    with urllib.request.urlopen(url + "/docs.md?db=demo") as r:
        body = r.read().decode()
        assert "text/markdown" in r.headers["Content-Type"]
        assert "Current database (demo)" in body
    assert benchmarks(Path(tmp)) is None
    full = {"db_bytes": 1, "when": "1", "workloads": {"a": {}, "b": {}}}
    for name, run in [("SQLite", full), ("Bloodrow", full), ("bloodrow-part", {**full, "when": "2", "workloads": {"a": {}}}),
                      ("DuckDB", {**full, "when": "3"})]:
        (Path(tmp) / f"{name}-medium.json").write_text(json.dumps({**run, "name": name}))
    assert benchmarks(Path(tmp))["ours"]["when"] == "1"
    with urllib.request.urlopen(url + "/vendor/editor.js") as r:
        assert r.headers["Content-Type"].startswith("text/javascript") and "default-src 'self'" in r.headers["Content-Security-Policy"]
    try:
        urllib.request.urlopen(url + "/vendor/../server.py")
        raise AssertionError("served a file outside vendor")
    except urllib.error.HTTPError as e:
        assert e.code == 404
    assert "https://" not in (ROOT / "site/index.html").read_text().replace("http://www.w3.org", "")
    # The real-data database: compare against a SQLite twin, and refuse writes.
    import sqlite3
    twin = Path(tmp) / "twin.sqlite"
    with sqlite3.connect(twin) as con:
        con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, x TEXT, y REAL)")
        con.executemany("INSERT INTO t VALUES (?, ?, ?)", [(1, "a\\b", 1.5), (2, None, 9.0)])
    db.close()
    server.dbs["real"] = Db(ENGINE, db.path, twin=twin)
    if (ROOT / "bench/results/report.html").exists():
        with urllib.request.urlopen(url + "/report") as r:
            assert r.headers["Content-Type"] == "text/html; charset=utf-8" and b"<" in r.read(100)

    def compare(sql):
        req = urllib.request.Request(url + "/api/compare", json.dumps({"sql": sql, "db": "real"}).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            return json.load(e)

    r = compare("SELECT * FROM t ORDER BY id")
    assert r["same"] and r["total"] == 2 and r["ms"] >= 0 and r["sqlite_ms"] >= 0, r
    assert compare("SELECT id FROM t UNION SELECT 7 FROM t ORDER BY 1")["same"]
    assert compare("SELECT ABS(id) FROM t")["unsupported"]
    assert "single SELECT" in compare("DELETE FROM t")["error"]
    huge = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n LIMIT 200000) SELECT i FROM n"
    assert "too large" in compare(huge)["error"]
    compare("WITH x AS (SELECT 1) DELETE FROM t")
    with sqlite3.connect(twin) as con:
        assert con.execute("SELECT COUNT(*) FROM t").fetchone() == (2,), "compare changed the SQLite copy"
    assert "read-only" in server.pick("real").run("DELETE FROM t")[0]["error"]
    r = server.pick("real").run("WITH w AS (SELECT id FROM t) SELECT * FROM w")[0]
    assert r["columns"] == ["id"] and r["total"] == 2, r
    # WITH reaches the engine on the read-only data, which must refuse anything but a SELECT after it.
    for write in ["DELETE FROM t", "UPDATE t SET x = 'z'", "INSERT INTO t VALUES (9, 'z', 1.0)", "DROP TABLE t"]:
        assert "error" in server.pick("real").run(f"WITH w AS (SELECT 1 FROM t) {write}")[0], write
    assert server.pick("real").run("SELECT COUNT(*) FROM t")[0]["rows"] == [["2"]], "a WITH statement changed the data"
    server.shutdown()
    server.close()
    db.close()
print("ok")
