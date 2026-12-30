#!/usr/bin/env python3
"""Bloodrow benchmark suite. Standard library only.

  bench.py suite NAME=CMD ... [--duckdb] [--scales small medium] [--rounds N] [--dir DIR] [--html FILE]
      every engine side by side, always with SQLite; the first NAME is the one the report is about
  bench.py report FILE.json ... --html FILE      the same report from saved results
  bench.py run NAME [--engine CMD] [--scale small|medium|large] [--rounds N] [--only TEXT] [--save FILE]
  bench.py compare OLD.json NEW.json [--threshold PCT]      did a change make anything slower?

PROTOCOL: an engine is any program run as `CMD DBFILE`. It reads one SQL statement per line on
stdin. For each it writes zero or more rows as `=a<TAB>b` (NULL is \\N; backslash, tab and newline
are escaped), then `OK` or `ERR message`, and flushes. A write is acknowledged by `OK`, so it must
be on disk by then.
"""
import argparse, hashlib, json, os, platform, random, shlex, shutil, statistics
import subprocess, sys, tempfile, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import report

SCALES = {"small": 10_000, "medium": 100_000, "large": 1_000_000}
CITIES = ["London", "Leeds", "York", "Bath", "Derby", "Truro", "Ely", "Wells"]


def reference():
    """Apple's bundled SQLite skips the full disk flush even with fullfsync=1, so it is not a fair yardstick."""
    exe, src = HERE / "sqlite_ref", HERE / "sqlite_ref.c"
    if not exe.exists() or exe.stat().st_mtime < src.stat().st_mtime:
        flags = ["-lsqlite3"]
        if sys.platform == "darwin":
            keg = Path("/opt/homebrew/opt/sqlite")
            if not (keg / "lib/libsqlite3.a").exists():
                sys.exit("the SQLite yardstick needs Homebrew's build: brew install sqlite")
            flags = [f"-I{keg}/include", f"{keg}/lib/libsqlite3.a", "-lz"]
        subprocess.run(["cc", "-O2", "-o", exe, src, *flags], check=True)
    return shlex.quote(str(exe))


def duckdb():
    """DuckDB from its Python package, driven from C. uv fetches the package if it is not already cached."""
    exe, src = HERE / "duckdb_ref", HERE / "duckdb_ref.c"
    if not exe.exists() or exe.stat().st_mtime < src.stat().st_mtime:
        subprocess.run(["cc", "-O2", "-o", exe, src], check=True)
    find = "import sysconfig as s, _duckdb; print(s.get_config_var('LIBDIR') + '/' + s.get_config_var('LDLIBRARY')); print(_duckdb.__file__)"
    libs = subprocess.run(["uv", "run", "-q", "--no-project", "--managed-python", "--with", "duckdb", "python", "-c", find],
                          check=True, capture_output=True, text=True).stdout.split("\n")[:2]
    return shlex.join([str(exe), *libs])


class Engine:
    def __init__(self, cmd, db):
        self.p = subprocess.Popen([*shlex.split(cmd), str(db)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def _reply(self):
        rows = []
        for line in self.p.stdout:
            line = line.rstrip(b"\n")
            if line == b"OK":
                return rows
            if line.startswith(b"ERR"):
                raise RuntimeError(line.decode())
            if not line.startswith(b"="):
                raise RuntimeError(f"bad protocol line: {line!r}")
            rows.append(line[1:])
        raise RuntimeError(f"engine exited early (status {self.p.wait()})")

    def one(self, sql):
        self.p.stdin.write(sql.encode() + b"\n")
        self.p.stdin.flush()
        return self._reply()

    def batch(self, sqls):
        """Send everything at once, so pipe round trips do not dominate."""
        data = "".join(s + "\n" for s in sqls).encode()

        def send():
            try:
                self.p.stdin.write(data)
                self.p.stdin.flush()
            except BrokenPipeError:
                pass  # _reply reports the early exit
        t = threading.Thread(target=send, daemon=True)
        t.start()
        out = []
        for i, sql in enumerate(sqls):
            try:
                out.append(self._reply())
            except RuntimeError as e:
                raise RuntimeError(f"{e}\n  in: {sql[:200]}") from None
        t.join()
        return out

    def close(self):
        self.p.stdin.close()
        try:
            self.p.wait(120)
        except subprocess.TimeoutExpired:  # an engine that never finishes must not hang the run
            self.kill()
        self.p.stdout.close()
        if self.p.returncode:
            raise RuntimeError(f"engine exit status {self.p.returncode}")

    def kill(self):
        self.p.kill()
        self.p.wait()
        for f in (self.p.stdin, self.p.stdout):
            try:
                f.close()
            except BrokenPipeError:
                pass


# ---------- data ----------
SCHEMA = [
    "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, city TEXT, age INTEGER)",
    "CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL, status TEXT, note TEXT)",
]
INDEX = "CREATE INDEX orders_user ON orders (user_id)"
COUNT = "SELECT COUNT(*), SUM(id) FROM orders"


def order_row(i, users, rng):
    # Quarters are exact in binary, so SUM and AVG do not depend on the order rows are added.
    status = rng.choice(["open", "paid", "sent", "void"])
    return f"({i}, {rng.randint(1, users)}, {rng.randint(4, 40000) / 4}, '{status}', 'order note {rng.randint(0, 9999):04d}')"


def rows(n):
    rng = random.Random(42)
    users = n // 10
    u = [f"({i}, 'user{i}', '{rng.choice(CITIES)}', {rng.randint(18, 90)})" for i in range(1, users + 1)]
    return u, [order_row(i, users, rng) for i in range(1, n + 1)]


def inserts(table, values, size):
    return [f"INSERT INTO {table} VALUES " + ", ".join(values[i:i + size]) for i in range(0, len(values), size)]


def tx(stmts):
    return ["BEGIN", *stmts, "COMMIT"]


# ---------- workloads ----------
# name, group, start state, statements, check query, latency?
#   start: "empty" (schema only), "loaded" (rows + index), "plain" (rows, no index)
#   latency: send one at a time and record p50/p99; otherwise send as a batch
#   ops: what the rate counts (rows written, or statements)
#   flush: mostly waiting for commits to reach the disk. DuckDB does not force the drive to write its cache
#          on macOS, so it sits these out.
#   closing: the time includes closing the database, where an engine may do work it put off
def workloads(n):
    rng = random.Random(7)
    users = n // 10
    u, o = rows(n)
    few = min(n, 10_000)
    ids = [rng.randint(1, n) for _ in range(few)]
    uids = [rng.randint(1, users) for _ in range(few)]
    new = [order_row(n + i, users, rng) for i in range(1, few + 1)]
    shuffled = new[:]
    rng.shuffle(shuffled)
    W = []

    def add(name, group, start, sql, ops=None, check=None, latency=False, flush=False, closing=False):
        W.append(dict(name=name, group=group, start=start, sql=sql, ops=ops or len(sql), check=check, latency=latency, flush=flush, closing=closing))

    sel = lambda s, k=1: [s] * k
    add("insert_commit_each", "write", "empty", inserts("orders", o[:200], 1), check=COUNT, latency=True, flush=True)
    add("insert_one_tx", "write", "empty", tx(inserts("orders", o[:few], 1)), few, COUNT)
    add("bulk_load", "write", "empty", tx(inserts("users", u, 500) + inserts("orders", o, 500)), n + users, COUNT)
    add("load_and_close", "write", "empty", tx(inserts("users", u, 500) + inserts("orders", o, 500)), n + users, closing=True)
    add("insert_random_order_indexed", "write", "loaded", tx(inserts("orders", shuffled, 1)), few, COUNT)
    add("create_index", "write", "plain", [INDEX], n, "SELECT COUNT(*) FROM orders WHERE user_id = 5")
    add("update_by_key", "write", "loaded", tx([f"UPDATE orders SET amount = 1.5 WHERE id = {i}" for i in ids]), check="SELECT SUM(amount) FROM orders")
    add("update_scan", "write", "loaded", ["UPDATE orders SET status = 'done' WHERE amount < 1000"], n, "SELECT COUNT(*) FROM orders WHERE status = 'done'")
    add("delete_by_key", "write", "loaded", tx([f"DELETE FROM orders WHERE id = {i}" for i in ids]), check=COUNT)
    add("delete_range", "write", "loaded", [f"DELETE FROM orders WHERE id > {n // 2}"], n // 2, COUNT)
    add("rollback", "write", "loaded", ["BEGIN", "UPDATE orders SET amount = 0.0", "ROLLBACK"], n, "SELECT SUM(amount) FROM orders")

    add("point_by_key", "read", "loaded", [f"SELECT * FROM orders WHERE id = {i}" for i in ids])
    add("point_by_key_latency", "read", "loaded", [f"SELECT * FROM orders WHERE id = {i}" for i in ids[:2000]], latency=True)
    add("point_missing", "read", "loaded", [f"SELECT * FROM orders WHERE id = {n + i}" for i in range(1, few + 1)])
    add("lookup_by_index", "read", "loaded", [f"SELECT id, amount FROM orders WHERE user_id = {i} ORDER BY id" for i in uids])
    add("range_by_key", "read", "loaded", [f"SELECT id, amount FROM orders WHERE id >= {i} AND id < {i + 100} ORDER BY id" for i in ids[:1000]])

    # What an app or a person asks all day. A good engine reads a few rows for each, not the whole table.
    some = lambda f, k=100: [f(i) for i in ids[:k]]
    add("count_all", "everyday", "loaded", sel("SELECT COUNT(*) FROM orders", 100))
    add("newest_id", "everyday", "loaded", sel("SELECT MAX(id) FROM orders", 100))
    add("first_page", "everyday", "loaded", sel("SELECT * FROM orders ORDER BY id LIMIT 20", 100))
    add("newest_page", "everyday", "loaded", sel("SELECT * FROM orders ORDER BY id DESC LIMIT 20", 100))
    add("list_of_keys", "everyday", "loaded", some(lambda i: f"SELECT * FROM orders WHERE id IN ({i}, {i // 2 + 1}, {i // 3 + 1}) ORDER BY id"))
    add("either_key", "everyday", "loaded", some(lambda i: f"SELECT * FROM orders WHERE id = {i} OR id = {i // 2 + 1} ORDER BY id"))
    add("index_range", "everyday", "loaded", some(lambda i: f"SELECT id, amount FROM orders WHERE user_id >= {i % users} AND user_id < {i % users + 5} ORDER BY id"))
    add("orders_of_user", "everyday", "loaded", some(lambda i: f"SELECT orders.id, users.name FROM orders JOIN users ON orders.user_id = users.id WHERE users.id = {i % users + 1} ORDER BY orders.id"))
    add("distinct_values", "everyday", "loaded", sel("SELECT DISTINCT status FROM orders ORDER BY status", 5))

    add("scan_filter", "analytics", "loaded", sel("SELECT COUNT(*) FROM orders WHERE amount > 5000 AND status = 'paid'", 10), 10 * n)
    add("scan_like", "analytics", "loaded", sel("SELECT COUNT(*) FROM orders WHERE note LIKE '%99%'", 10), 10 * n)
    add("sum_avg_min_max", "analytics", "loaded", sel("SELECT SUM(amount), AVG(amount), MIN(amount), MAX(amount) FROM orders", 10), 10 * n)
    add("group_few", "analytics", "loaded", sel("SELECT status, COUNT(*), SUM(amount) FROM orders GROUP BY status ORDER BY status", 10), 10 * n)
    add("group_many", "analytics", "loaded", ["SELECT user_id, COUNT(*), SUM(amount) FROM orders GROUP BY user_id ORDER BY user_id"], n)
    add("sort_all", "analytics", "loaded", ["SELECT id, amount FROM orders ORDER BY amount, id"], n)
    add("top_10", "analytics", "loaded", sel("SELECT id, amount FROM orders ORDER BY amount DESC, id LIMIT 10", 10), 10 * n)
    add("join_filter", "analytics", "loaded", ["SELECT orders.id, users.name FROM orders JOIN users ON orders.user_id = users.id WHERE users.city = 'York' ORDER BY orders.id"], n)
    add("join_group", "analytics", "loaded", ["SELECT users.city, COUNT(*), SUM(orders.amount) FROM orders JOIN users ON orders.user_id = users.id GROUP BY users.city ORDER BY users.city"], n)
    add("join_no_index", "analytics", "loaded", [f"SELECT COUNT(*), SUM(users.id) FROM orders JOIN users ON users.age = orders.user_id WHERE orders.id <= {n // 100}"], n // 100)
    add("group_having", "analytics", "loaded", ["SELECT user_id, COUNT(*) FROM orders GROUP BY user_id HAVING COUNT(*) > 15 ORDER BY user_id"], n)
    add("group_text", "analytics", "loaded", ["SELECT note, COUNT(*), MAX(amount) FROM orders GROUP BY note ORDER BY note LIMIT 50"], n)
    add("full_export", "analytics", "loaded", ["SELECT * FROM orders ORDER BY id"], n)

    mixed = []
    for k in range(few):
        i = ids[k]
        mixed.append(f"UPDATE orders SET amount = {k % 100}.25 WHERE id = {i}" if k % 10 == 0 else f"SELECT * FROM orders WHERE id = {i}")
    add("mixed_90_read_10_write", "mixed", "loaded", tx(mixed), few, "SELECT SUM(amount) FROM orders")

    # A small shop: each order is its own transaction, saved to the disk before the next one starts.
    shop = []
    for k in range(50):
        shop += tx([f"SELECT name, city FROM users WHERE id = {uids[k]}", f"INSERT INTO orders VALUES ({n + k + 1}, {uids[k]}, 12.5, 'open', 'from the shop')",
                    f"SELECT id, amount, status FROM orders WHERE user_id = {uids[k]} ORDER BY id DESC LIMIT 5"])
    add("shop_orders", "mixed", "loaded", shop, 50, COUNT, latency=True, flush=True)

    # Two first questions: one that needs no index, and one that an engine may have to build its index for.
    add("reopen", "startup", "loaded", None, 1, COUNT)
    add("reopen_indexed", "startup", "loaded", None, 1, COUNT)
    return W


# ---------- running ----------
def build_state(cmd, path, state, n):
    u, o = rows(n) if state != "empty" else ([], [])
    e = Engine(cmd, path)
    e.batch(SCHEMA + (tx(inserts("users", u, 500) + inserts("orders", o, 500)) if u else []) + ([INDEX] if state == "loaded" else []))
    e.close()


def copy_db(src, dst_dir):
    """An engine may keep side files, so each state lives in its own folder."""
    shutil.rmtree(dst_dir, ignore_errors=True)
    shutil.copytree(src, dst_dir)
    return dst_dir / "db"


def canon(value):
    if value == b"\\N":
        return "NULL"
    try:
        return f"{float(value) + 0:.9g}"  # + 0 because SQLite before 3.46 stores -0.0 as 0
    except ValueError:
        return value.decode()


def digest(replies):
    h = hashlib.sha256()
    for reply in replies:
        for row in reply:
            h.update("\t".join(canon(v) for v in row.split(b"\t")).encode() + b"\n")
        h.update(b";")
    return h.hexdigest()[:16]


def run_once(cmd, w, db):
    lat = []
    if w["sql"] is None:  # reopen: process start until the first answer
        t = time.perf_counter()
        e = Engine(cmd, db)
        out = [e.one("SELECT COUNT(*) FROM orders WHERE user_id = 5" if w["name"] == "reopen_indexed" else "SELECT COUNT(*) FROM users")]
        secs = time.perf_counter() - t
    else:
        e = Engine(cmd, db)
        e.one("SELECT COUNT(*) FROM users")  # exclude opening the file
        t = time.perf_counter()
        if w["latency"]:
            out = []
            for s in w["sql"]:
                a = time.perf_counter()
                out.append(e.one(s))
                lat.append(time.perf_counter() - a)
        else:
            out = e.batch(w["sql"])
        if w["closing"]:
            e.close()
            return time.perf_counter() - t, lat, digest(out)
        secs = time.perf_counter() - t
    if w["check"]:
        out.append(e.one(w["check"]))
    e.close()
    return secs, lat, digest(out)


def run_all(engines, scale, rounds, only="", log=lambda line: print(line, flush=True)):
    """Results by engine name. Engines take turns on each workload, so a slow spell on the machine hits them all."""
    n = SCALES[scale]
    todo = [w for w in workloads(n) if only in w["name"]]
    if not todo:
        sys.exit(f"no workload matches {only!r}")
    ref, out = reference(), {}
    states = {w["start"] for w in todo}
    with tempfile.TemporaryDirectory(prefix="bloodrow-bench-") as tmp:
        tmp = Path(tmp)
        homes = {None: ref} | engines
        for k, (who, cmd) in enumerate(homes.items()):
            for state in states:
                (tmp / str(k) / state).mkdir(parents=True)
                build_state(cmd, tmp / str(k) / state / "db", state, n)
        home = {who: tmp / str(k) for k, who in enumerate(homes)}
        want = {w["name"]: run_once(ref, w, copy_db(home[None] / w["start"], tmp / "work"))[2] for w in todo}
        got = {(who, w["name"]): dict(secs=[], lat=[], error=None) for who in engines for w in todo}
        for turn in range(rounds):
            for w in todo:
                # Whoever runs first follows the last engine's mess, so each round starts with a different one.
                order = list(engines.items())
                for who, cmd in order[turn % len(order):] + order[:turn % len(order)]:
                    g = got[who, w["name"]]
                    if w["flush"] and "duckdb_ref" in cmd:
                        g["error"] = "left out: does not flush the drive's cache"
                    if g["error"]:
                        continue
                    try:
                        s, lat, answer = run_once(cmd, w, copy_db(home[who] / w["start"], tmp / "work"))
                        if answer != want[w["name"]]:
                            g["error"] = "wrong answer (differs from SQLite)"
                        g["secs"].append(s)
                        g["lat"] += lat
                    except RuntimeError as e:
                        g["error"] = str(e)
        when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        for who in engines:
            log(f"{who}, {scale} ({n:,} orders), {rounds} rounds")
            results = {}
            for w in todo:
                name, g = w["name"], got[who, w["name"]]
                r = results[name] = dict(group=w["group"], ops=w["ops"])
                if g["error"]:
                    r["error"] = g["error"]
                    log(f"  {'--  ' if g['error'].startswith('left out') else 'FAIL'} {name:<30} {g['error']}")
                    continue
                t, lat = g["secs"], sorted(g["lat"])
                med = statistics.median(t)
                r |= dict(seconds=med, min=min(t), max=max(t), ops_per_s=w["ops"] / med)
                if lat:
                    r |= dict(p50_ms=lat[len(lat) // 2] * 1e3, p99_ms=lat[int(len(lat) * .99)] * 1e3)
                log(f"  ok   {name:<30} {med * 1e3:>10.2f} ms {r['ops_per_s']:>14,.0f} ops/s")
            loaded = home[who] / "loaded"
            out[who] = dict(name=who, scale=scale, rows=n, rounds=rounds, when=when,
                            machine=f"{platform.system()} {platform.release()} {platform.machine()}, {os.cpu_count()} cores",
                            db_bytes=sum(f.stat().st_size for f in loaded.glob("*")) if loaded.exists() else None, workloads=results)
    return out


def run(cmd, scale, rounds, only="", log=print):
    return run_all({"engine": cmd}, scale, rounds, only, log)["engine"]


# ---------- comparing ----------
def compare(old, new, threshold):
    """Rows of (name, group, old s, new s, speed-up, verdict). A change only counts if the ranges do not overlap."""
    out = []
    for name, b in new["workloads"].items():
        a = old["workloads"].get(name)
        if a is None:
            out.append((name, b["group"], None, b.get("seconds"), None, "new"))
        elif "error" in b:
            out.append((name, b["group"], a.get("seconds"), None, None, "FAILED"))
        elif "error" in a:
            out.append((name, b["group"], None, b["seconds"], None, "fixed"))
        else:
            x = a["seconds"] / b["seconds"]
            verdict = "same"
            if x > 1 + threshold / 100 and b["max"] < a["min"]:
                verdict = "faster"
            elif x < 1 / (1 + threshold / 100) and b["min"] > a["max"]:
                verdict = "slower"
            out.append((name, b["group"], a["seconds"], b["seconds"], x, verdict))
    for name, a in old["workloads"].items():
        if name not in new["workloads"]:
            out.append((name, a["group"], a.get("seconds"), None, None, "MISSING"))
    return out


def geomean(table):
    xs = [r[4] for r in table if r[4]]
    return statistics.geometric_mean(xs) if xs else None


def ms(s):
    return "-" if s is None else f"{s * 1e3:,.2f}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="do", required=True)
    u = sub.add_parser("suite")
    u.add_argument("engines", nargs="+", metavar="NAME=CMD")
    u.add_argument("--duckdb", action="store_true", help="add DuckDB (needs uv)")
    u.add_argument("--scales", nargs="+", choices=SCALES, default=["small", "medium"])
    u.add_argument("--rounds", type=int, default=5)
    u.add_argument("--only", default="")
    u.add_argument("--dir", type=Path, help="save each engine's results here")
    u.add_argument("--html", type=Path)
    p = sub.add_parser("report")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--html", type=Path, required=True)
    r = sub.add_parser("run")
    r.add_argument("name")
    r.add_argument("--engine", help="command; default is the SQLite reference")
    r.add_argument("--scale", choices=SCALES, default="small")
    r.add_argument("--rounds", type=int, default=5)
    r.add_argument("--only", default="")
    r.add_argument("--save")
    c = sub.add_parser("compare")
    c.add_argument("old")
    c.add_argument("new")
    c.add_argument("--threshold", type=float, default=10, help="percent change to ignore as noise")
    a = ap.parse_args()

    if a.do == "report":
        a.html.write_text(report.page([json.loads(f.read_text()) for f in a.files]))
        return
    if a.do != "compare" and a.rounds < 1:
        ap.error("--rounds must be at least 1")
    if a.do == "suite":
        if any("=" not in e for e in a.engines):
            ap.error("name each engine, as in bloodrow=./bloodrow")
        engines = dict(e.split("=", 1) for e in a.engines) | {"SQLite": reference()} | ({"DuckDB": duckdb()} if a.duckdb else {})
        if a.dir:
            a.dir.mkdir(parents=True, exist_ok=True)
        found = [r for scale in a.scales for r in run_all(engines, scale, a.rounds, a.only).values()]
        for r in found if a.dir else []:
            (a.dir / f"{r['name'].lower().replace(' ', '-')}-{r['scale']}.json").write_text(json.dumps(r, indent=1) + "\n")
        if a.html:
            a.html.write_text(report.page(found))
        sys.exit(any("error" in w and not w["error"].startswith("left out") for r in found for w in r["workloads"].values()))
    if a.do == "run":
        res = run_all({a.name: a.engine or reference()}, a.scale, a.rounds, a.only)[a.name]
        if a.save:
            Path(a.save).write_text(json.dumps(res, indent=1) + "\n")
        sys.exit(any("error" in w for w in res["workloads"].values()))

    old, new = (json.loads(Path(p).read_text()) for p in (a.old, a.new))
    if old["scale"] != new["scale"]:
        sys.exit(f"cannot compare scale {old['scale']} with {new['scale']}")
    if old["machine"] != new["machine"]:
        print(f"warning: different machines ({old['machine']} / {new['machine']})")
    table = compare(old, new, a.threshold)
    print(f"{'workload':<30} {old['name'][:14] + ' ms':>17} {new['name'][:14] + ' ms':>17} {'speed-up':>9}")
    for name, _, x, y, s, v in table:
        print(f"{name:<30} {ms(x):>17} {ms(y):>17} {f'{s:.2f}x' if s else '-':>9}  {v}")
    gm = geomean(table)
    print(f"\noverall: {f'{gm:.2f}x' if gm else 'n/a'} (geometric mean, above 1 is faster)")
    sys.exit(any(t[5] in ("slower", "FAILED", "MISSING") for t in table))


if __name__ == "__main__":
    main()
