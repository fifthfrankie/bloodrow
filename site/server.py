#!/usr/bin/env python3
"""Local Bloodrow site: python3 site/server.py, then open http://127.0.0.1:8765. Standard library only."""
import json, re, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import links

SITE = Path(__file__).resolve().parent
ROOT = SITE.parent
ENGINE = ROOT / "bloodrow"
MAX_ROWS = 1000
# The engine takes only a SELECT after WITH, so this cannot lead into a write (test_server.py checks).
READS = re.compile(r"(select|show|with)\b", re.I)
MAX_COMPARE = 100_000  # a comparison holds every row twelve times over
TYPES = {".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2", ".txt": "text/plain"}
# The page can query the database, so the browser must not load anything from elsewhere.
POLICY = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"


def split(sql):
    """Statements split on ; outside quotes. The engine takes one per line."""
    # The engine has no comments: drop -- ones that are outside quotes.
    sql = re.sub(r"('[^']*')|--[^\n]*", lambda m: m[1] or "", sql)
    parts = re.findall(r"(?:'[^']*'|[^';]|')+", sql)
    out = []
    for p in parts:
        bits = re.split(r"('[^']*')", p)
        if any("\n" in b or "\r" in b for b in bits[1::2]):
            raise ValueError("a text value cannot contain a new line")
        bits[::2] = [re.sub(r"[\r\n]+", " ", b) for b in bits[::2]]
        if "".join(bits).strip():
            out.append("".join(bits).strip())
    return out


SHOW_HEADERS = {
    "tables": ["name", "rows"],
    "columns": ["name", "type", "key", "indexed"],
    "constraints": ["table", "kind", "column", "detail"],
    "indexes": ["table", "name", "column", "unique"],
    "statistics": ["table", "column", "rows", "distinct", "nulls"],
}


def headers(sql, tables):
    """Column names for a result: the engine sends values only."""
    if m := re.match(r"\s*show\s+(tables|columns|constraints|indexes|statistics)\b", sql, re.I):
        return SHOW_HEADERS[m[1].lower()]
    # Quoted text is blanked, keeping positions, so a comma or FROM inside it is not read as SQL.
    bare = re.sub(r"'[^']*'", lambda q: "'" + "_" * (len(q[0]) - 2) + "'", sql)
    return select_columns(sql, bare, {t["name"].lower(): [c["name"] for c in t["columns"]] for t in tables})


def outside_brackets(bare):
    """The text with everything inside brackets blanked, positions kept."""
    out, depth = [], 0
    for ch in bare:
        depth -= ch == ")"
        out.append("_" if depth else ch)
        depth += ch == "("
    return "".join(out)


def select_columns(sql, bare, known):
    """The headings of a SELECT, or WITH ... SELECT; `known` maps each table's name to its columns."""
    top = outside_brackets(bare)
    if re.match(r"\s*with\b", top, re.I):
        for cte in re.finditer(r"(\w+)\s*(\(_*\))?\s*\bas\s*\(", top, re.I):
            end = top.index(")", cte.end())
            listed = cte[2] and re.findall(r"\w+", sql[cte.start(2):cte.end(2)])
            known = {**known, cte[1].lower(): listed or select_columns(sql[cte.end():end], bare[cte.end():end], known)}
    m = re.search(r"\bselect\s+(?:distinct\s+|all\s+)?(.*?)(?:(?<!\bas)\s+from\b(.*?))?"
                  # A clause word ends it only where it starts a clause: the engine takes any of them as a name.
                  r"(?<!,)(?<!\bas)(?<!\bfrom)(?<!\bselect)"
                  r"(?=\s+(?:where|having|limit\s+\d+|(?:group|order)\s+by|(?:union|except|intersect)\s+(?:all\s+)?select)\b|\s*$)", top, re.I | re.S)
    if not m:
        return []
    sources = []  # (what the statement calls it, its columns), in order
    for src in re.finditer(r"(?:^|\bjoin\b|,)\s*(\(|\w+)", m[2] or "", re.I):
        at = m.start(2) + src.start(1)
        if src[1] == "(":
            end = top.index(")", at)
            name, cols = "", select_columns(sql[at + 1:end], bare[at + 1:end], known)
        else:
            end = at + len(src[1]) - 1
            name, cols = src[1], known.get(src[1].lower(), [])
        alias = re.match(r"\s+(?:as\s+)?(?!(?:on|join|left|inner|offset)\b)([a-z_]\w*)", top[end + 1:m.end(2)], re.I)
        sources.append(((alias[1] if alias else name).lower(), cols))
    out, start = [], m.start(1)
    for i in range(m.start(1), m.end(1) + 1):
        if i < m.end(1) and top[i] != ",":
            continue
        item = bare[start:i].strip()
        if star := re.fullmatch(r"(?:(\w+)\s*\.\s*)?\*", item):
            out += [c for name, cols in sources if not star[1] or name == star[1].lower() for c in cols]
        else:
            # A column is headed by its alias. Without AS, a last word that finishes an expression is not one.
            item = bare[start:i]
            alias = re.search(r"\s+as\s+([a-z_]\w*)\s*$", item, re.I) or re.search(
                r"[\w)'](?<!\bis)(?<!\bor)(?<!\bnot)(?<!\band)(?<!\blike)(?<!\bbetween)\s+(?!(?:end|null)\s*$)([a-z_]\w*)\s*$", item, re.I)
            out.append(alias[1] if alias else sql[start:i].strip())
        start = i + 1
    return out


def benchmarks(folder):
    """The newest complete medium-scale run of ours beside SQLite's, or None."""
    runs = sorted((json.loads(p.read_text()) for p in folder.glob("*-medium.json")), key=lambda run: (run["when"], run["name"]))
    sqlite = next((run for run in reversed(runs) if run["name"].lower().startswith("sqlite")), None)
    if not sqlite:
        return None
    # A partial run (--only) is not comparable.
    ours = [run for run in runs if run["name"].lower().startswith("bloodrow") and run.get("db_bytes")
            and sqlite["workloads"].keys() <= run["workloads"].keys()]
    return {"ours": ours[-1], "sqlite": sqlite} if ours else None


def agent_docs(db, name):
    """Markdown summary for humans and agents, generated from the live database."""
    with db.lock:
        tables = db.schema()
        links = db.fk_links()
    lines = [
        "# Bloodrow",
        "",
        "Bloodrow is a small SQL database engine written in Blood, with a local web UI.",
        "This page is generated from the running app so agents and people see the same facts.",
        "",
        "## Run locally",
        "",
        "```bash",
        "./build.sh",
        "./bloodrow my.db",
        "python3 site/server.py",
        "```",
        "",
        "Open http://127.0.0.1:8765 for the web UI.",
        "",
        "## SQL surface",
        "",
        "- Statements: CREATE TABLE, CREATE INDEX, CREATE UNIQUE INDEX, DROP TABLE, INSERT, SELECT, UPDATE, DELETE, BEGIN, COMMIT, ROLLBACK, SHOW TABLES/COLUMNS/CONSTRAINTS/INDEXES/STATISTICS.",
        "- Schema rules: PRIMARY KEY, NOT NULL, UNIQUE, DEFAULT, CHECK, REFERENCES (foreign keys).",
        "- Query features: JOIN, LEFT JOIN, subqueries, WITH, UNION, EXCEPT, INTERSECT, window functions, CASE, ROUND, SUBSTR, AS, DISTINCT, IN, BETWEEN, LIKE, GROUP BY, HAVING, ORDER BY, LIMIT, OFFSET.",
        "- Data is local. The real-data view is read-only in the web UI.",
        "",
        "## API",
        "",
        "- `GET /api/schema?db=demo|real` — tables and columns.",
        "- `GET /api/links?db=demo|real` — foreign-key relationships.",
        "- `GET /api/examples` — checked example queries.",
        "- `POST /api/query` JSON `{sql, db, start?}` — run SQL; rows are paged by `start`.",
        "- `POST /api/compare` JSON `{sql, db}` — compare one SELECT/WITH against SQLite.",
        "- `GET /llms.txt` — this agent-readable summary.",
        "- `GET /docs.md` — the same summary as Markdown.",
        "",
        f"## Current database ({name})",
        "",
    ]
    if not tables:
        lines += ["No tables yet.", ""]
    for t in tables:
        cols = ", ".join(("PK " if c["key"] else "") + c["name"] + " " + c["type"] + (" UNIQUE/INDEX" if c["indexed"] and not c["key"] else "") for c in t["columns"])
        lines.append(f"- {t['name']} ({t['rows']} rows): {cols}")
    if links:
        lines += ["", "## Relationships", ""]
        for l in links:
            lines.append(f"- {l['from_table']}.{l['from_column']} -> {l['to_table']}.{l['to_column']}")
    lines += ["", "## Example", "", "```sql",
              "SELECT city, COUNT(*) AS people FROM users GROUP BY city ORDER BY people DESC;",
              "```", ""]
    return "\n".join(lines)


def decode(value):
    if value == r"\N":
        return None
    return re.sub(r"\\(.)", lambda m: {"t": "\t", "n": "\n"}.get(m[1], m[1]), value)


def suite():
    """The checked questions and SQL probes from datasets/queries.py, and the helpers that time them."""
    sys.path.insert(0, str(ROOT / "datasets"))
    import queries
    return queries


class Db:
    def __init__(self, engine, path, twin=None):
        """With a twin (the same data in SQLite) queries can be compared, and writes are refused to keep them equal."""
        self.engine, self.path, self.p, self.lock = str(engine), Path(path), None, threading.Lock()
        self.twin = twin

    def close(self):
        if self.p:
            self.p.stdin.close()
            self.p.wait()
            self.p = None

    def one(self, sql, start=0):
        if not self.p or self.p.poll() is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.p = subprocess.Popen([self.engine, self.path], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.p.stdin.write(sql.encode() + b"\n")
        self.p.stdin.flush()
        rows, total = [], 0
        for line in self.p.stdout:
            line = line.decode().rstrip("\n")
            if line == "OK":
                return {"rows": rows, "total": total}
            if line.startswith("ERR"):
                return {"error": line[4:]}
            if total >= start and len(rows) < MAX_ROWS:
                rows.append([decode(v) for v in line[1:].split("\t")])
            total += 1
        self.p = None
        raise OSError("the engine stopped; is another program using this database?")

    def ask(self, sql):
        r = self.one(sql)
        if "error" in r:
            raise ValueError(r["error"])
        return r["rows"]

    def schema(self):
        return [{"name": name, "rows": int(rows), "columns": [
                    {"name": c, "type": kind, "key": key == "1", "indexed": indexed == "1"}
                    for c, kind, key, indexed in self.ask(f"SHOW COLUMNS FROM {name}")]}
                for name, rows in self.ask("SHOW TABLES")]

    def fk_links(self):
        """Foreign keys recorded in the database itself."""
        out = []
        for table, kind, column, detail in self.ask("SHOW CONSTRAINTS"):
            if kind == "FOREIGN KEY":
                to_table, _, to_column = detail.rpartition(".")
                out.append({"from_table": table, "from_column": column, "to_table": to_table, "to_column": to_column})
        return out

    def run(self, sql, start=0):
        with self.lock:
            parts = split(sql)
            if start < 0 or (start and (len(parts) != 1 or not READS.match(parts[0]))):
                raise ValueError("load more works on one SELECT at a time")
            results = []
            for s in parts:
                started = time.perf_counter()
                if self.twin and not READS.match(s):
                    results.append({"sql": s, "error": "the real data is read-only here: switch to the demo database to change data"})
                    break
                r = self.one(s, start)
                r["ms"] = round((time.perf_counter() - started) * 1000, 2)
                if "rows" in r:
                    r["columns"] = headers(s, self.schema())
                results.append({"sql": s, **r})
                if "error" in r:
                    break
            return results

    def compare(self, sql):
        """The same SELECT on Bloodrow and SQLite: middle time of five runs each, and whether the answers agree."""
        statements = split(sql)
        if not self.twin:
            raise ValueError("this database has no SQLite copy to compare with")
        if len(statements) != 1 or not re.match(r"(select|with)\b", statements[0], re.I):
            raise ValueError("compare takes a single SELECT")
        q, sql, theirs = suite(), statements[0], None
        with self.lock:
            self.one("SHOW TABLES")  # starts the engine if needed
            ours = q.Engine.__new__(q.Engine)  # the running engine: it cannot be opened twice
            ours.p = self.p
            out, raw = {"sql": sql}, None
            try:
                theirs = q.Engine(q.reference(), self.twin)
                theirs.one("PRAGMA query_only=1")  # WITH can lead into a write: never let it change the copy
                # Counted first, by SQLite, so a huge result is never loaded into memory.
                size = int(theirs.one(f"SELECT COUNT(*) FROM ({sql})")[0])
                if size > MAX_COMPARE:
                    raise ValueError(f"too large to compare: {size:,} rows, the limit is {MAX_COMPARE:,}; add a LIMIT")
                try:
                    raw = ours.one(sql)
                    out["ms"], rows = q.ask(ours, sql)
                except RuntimeError as e:
                    if not str(e).startswith("ERR "):
                        self.p = None
                        raise OSError(f"Bloodrow stopped: {e}") from None
                    out["unsupported"], raw = str(e).removeprefix("ERR "), None
                out["sqlite_ms"], expected = q.ask(theirs, sql)
            except RuntimeError as e:
                raise ValueError(f"SQLite: {str(e).removeprefix('ERR ')}") from None
            except (SystemExit, subprocess.CalledProcessError) as e:
                raise ValueError(f"cannot build the SQLite yardstick: {e}") from None
            finally:
                if theirs:
                    theirs.p.kill()
                    theirs.p.wait()
            if raw is not None:
                outer = re.sub(r"'[^']*'", "", sql)
                while "(" in outer and outer != (outer := re.sub(r"\([^()]*\)", "", outer)):
                    pass
                if not re.search(r"\border\s+by\b", outer, re.I):  # without it the row order is not fixed
                    rows, expected = sorted(rows, key=repr), sorted(expected, key=repr)
                out.update(same=q.agree(rows, expected), total=len(raw), columns=headers(sql, self.schema()),
                           rows=[[decode(v) for v in row.decode().split("\t")] for row in raw[:20]])
            return out


class Handler(BaseHTTPRequestHandler):
    def log_request(self, *args):
        pass

    def reply(self, body, kind="application/json", status=200):
        if kind == "application/json":
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Security-Policy", POLICY)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        """Stops other websites in your browser from reaching the database."""
        host = f"127.0.0.1:{self.server.server_port}"
        ok = self.headers.get("Host") == host and self.headers.get("Origin") in (None, f"http://{host}")
        if not ok:
            self.reply({"error": "local requests only"}, status=403)
        return ok

    def do_GET(self):
        if not self.local():
            return
        url = urlsplit(self.path)
        if url.path == "/report" and (ROOT / "bench/results/report.html").exists():
            self.reply((ROOT / "bench/results/report.html").read_bytes(), "text/html")
        elif url.path == "/api/databases":
            self.reply([name for name in self.server.dbs])
        elif url.path == "/api/examples":
            q = suite()
            self.reply({"questions": [{"title": t, "sql": s} for t, s in q.WORKS],
                        "features": [{"title": t, "sql": s} for t, s in q.PROBES]})
        elif url.path == "/api/schema":
            try:
                with self.server.lock:
                    db = self.server.pick(parse_qs(url.query).get("db", ["demo"])[0])
                    with db.lock:
                        tables = db.schema()
            except (OSError, ValueError, KeyError) as e:
                return self.reply({"error": str(e)}, status=500)
            self.reply(tables)
        elif url.path == "/api/links":
            try:
                with self.server.lock:
                    name = parse_qs(url.query).get("db", ["demo"])[0]
                    db = self.server.pick(name)
                    with db.lock:
                        found = db.fk_links()
                        seen = {(l["from_table"].lower(), l["from_column"].lower(),
                                 l["to_table"].lower(), l["to_column"].lower()) for l in found}
                        for l in links.for_db(name, db.schema()):
                            key = (l["from_table"].lower(), l["from_column"].lower(),
                                   l["to_table"].lower(), l["to_column"].lower())
                            if key not in seen:
                                found.append(l)
                                seen.add(key)
            except (OSError, ValueError, KeyError) as e:
                return self.reply({"error": str(e)}, status=500)
            self.reply(found)
        elif self.path == "/api/bench":
            try:
                self.reply(benchmarks(ROOT / "bench/results"))
            except (OSError, ValueError, KeyError) as e:
                self.reply({"error": f"cannot read the benchmark results: {e}"}, status=500)
        elif url.path in ("/llms.txt", "/docs.md"):
            try:
                with self.server.lock:
                    name = parse_qs(url.query).get("db", ["demo"])[0]
                    db = self.server.pick(name)
                    doc = agent_docs(db, name)
            except (OSError, ValueError, KeyError) as e:
                return self.reply({"error": str(e)}, status=500)
            kind = "text/plain" if url.path == "/llms.txt" else "text/markdown"
            self.reply(doc.encode(), kind)
        elif self.path == "/":
            self.reply((SITE / "index.html").read_bytes(), "text/html")
        elif self.path in (files := {f"/vendor/{f.name}": f for f in (SITE / "vendor").iterdir()}):
            self.reply(files[self.path].read_bytes(), TYPES[files[self.path].suffix])
        else:
            self.reply({"error": "not found"}, status=404)

    def do_POST(self):
        if not self.local():
            return
        if self.path not in ("/api/query", "/api/compare") or self.headers.get("Content-Type") != "application/json":
            return self.reply({"error": "not found"}, status=404)
        try:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            with self.server.lock:  # so another request cannot switch databases underneath this one
                db = self.server.pick(body.get("db", "demo"))
                result = db.run(body["sql"], int(body.get("start") or 0)) if self.path == "/api/query" else db.compare(body["sql"])
            self.reply(result)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            self.reply({"error": str(e)}, status=400)


class Server(ThreadingHTTPServer):
    def pick(self, name):
        """The named database, with the others closed: only one is held in memory."""
        chosen = self.dbs[name]
        for other in self.dbs.values():
            if other is not chosen:
                with other.lock:
                    other.close()
        return chosen

    def close(self):
        for db in self.dbs.values():
            db.close()


def serve(db, port, real=None):
    server = Server(("127.0.0.1", port), Handler)
    server.lock = threading.Lock()
    server.dbs = {"real": real, "demo": db} if real else {"demo": db}
    return server


if __name__ == "__main__":
    if not ENGINE.exists():
        sys.exit("no engine yet: run ./build.sh first")
    data, real = ROOT / "datasets/data", None
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else SITE / "data/demo.bloodrow"
    if path.resolve() == (data / "datasets.db").resolve():
        path = SITE / "data/demo.bloodrow"  # the real data is already listed, read-only
    db = Db(ENGINE, path)
    if (data / "datasets.db").exists() and (data / "datasets.sqlite").exists():
        real = Db(ENGINE, data / "datasets.db", twin=data / "datasets.sqlite")
    else:
        print("no real datasets yet: uv run --no-project --with duckdb python datasets/load.py")
    server = serve(db, 8765, real)
    print("Bloodrow site on http://127.0.0.1:8765  (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.close()
