<p align="center"><img src="docs/mark.svg" width="88" alt=""></p>
<h1 align="center">Bloodrow</h1>
<p align="center"><b>Every row, kept.</b><br>A small SQL database written from scratch in <a href="https://github.com/anomalyco/blood">Blood</a>, and checked against SQLite at every step.</p>
<p align="center">
  <a href="https://github.com/fifthfrankie/bloodrow/actions/workflows/ci.yml"><img src="https://github.com/fifthfrankie/bloodrow/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-7A0F22" alt="MIT licence"></a>
</p>

![The Bloodrow page: a query over 336,776 flights, with its answer and time](docs/query.png)

> [!WARNING]
> **This is an experiment. Do not keep real data in it.** Blood is pre-alpha, and its memory-safety checker has known gaps. So this database can have bugs that no test here has found.

## Why

Blood is a systems language that was a few weeks old when this was written. Bloodrow asks how good a database you can build in it, and answers with evidence rather than adjectives:

- **Is it right?** Tens of thousands of random statements must give SQLite's answer.
- **Is it safe?** The program is killed mid-write, over and over, and must never lose a confirmed change.
- **Is it quick?** 42 workloads run beside SQLite and DuckDB, and the results are published, including the ones it loses.

It is also small enough to read: about 4,000 lines, with its own parser, planner, storage, compression layout and Parquet reader.

## What it does

| | |
|---|---|
| **Tables** | `INTEGER`, `REAL`, `TEXT` and `NULL`. `CREATE`, `DROP`, `INSERT`, `UPDATE`, `DELETE` |
| **Schema rules** | `PRIMARY KEY`, `NOT NULL`, `UNIQUE`, `DEFAULT`, `CHECK`, foreign keys |
| **Queries** | `JOIN`, `LEFT JOIN`, `GROUP BY`, `HAVING`, `DISTINCT`, `CASE`, `IN`, `BETWEEN`, `LIKE`, `ORDER BY`, `LIMIT`, `OFFSET` |
| **Deeper queries** | Subqueries, `WITH`, `UNION`, `EXCEPT`, `INTERSECT`, and window functions (`ROW_NUMBER`, `RANK`, `DENSE_RANK`, `LAG`, `LEAD`, and totals with `OVER`) |
| **Transactions** | `BEGIN`, `COMMIT`, `ROLLBACK`. A write is confirmed only once it is on the disk |
| **Storage** | One compressed file with checksums, which recovers after a crash |
| **Moving data** | Parquet import and export, and one-command backup |
| **Web page** | An editor, a schema diagram, and a button that runs your query on SQLite too |

It is stricter than SQLite on purpose. Text in a number column, integer overflow, or a column missing from `GROUP BY` is an error, not a guess.

## Quick start

You need **macOS 15 or later on Apple silicon**, or **Linux** (x86-64 or arm64), with `curl` and a C compiler: Xcode's command line tools on a Mac, Clang 16 or later on Linux. The web page and tests also need Python 3.10 or later.

```bash
git clone https://github.com/fifthfrankie/bloodrow.git
cd bloodrow
./build.sh
```

The first build downloads the exact Blood compiler it needs (0.0.26), checks its fingerprint, and keeps it in `.toolchain/` inside this folder. Nothing is installed anywhere else, though Blood keeps a build cache in `~/.cache/blood`.

### On the web page

```bash
python3 site/server.py
```

Open http://127.0.0.1:8765 and press **Load sample data**. The page works offline and answers only to your own computer.

### On the command line

Each line is one SQL statement:

```bash
./bloodrow shop.db <<'SQL'
CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL, city TEXT DEFAULT 'York')
CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id), amount REAL CHECK (amount > 0))
INSERT INTO users (id, name) VALUES (1, 'Ada'), (2, 'Bob')
INSERT INTO orders VALUES (1, 1, 10.5), (2, 1, 2.25), (3, 2, 7)
SELECT u.name, SUM(o.amount) AS spent FROM orders o JOIN users u ON o.user_id = u.id GROUP BY u.name ORDER BY spent DESC
INSERT INTO orders VALUES (4, 99, 5.0)
SQL
```

Rows start with `=`, and each statement ends with `OK` or `ERR`:

```text
OK
OK
OK
OK
=Ada	12.75
=Bob	7.0
OK
ERR FOREIGN KEY constraint failed: orders.user_id -> users.id
```

## Examples

**Rank customers, and keep only the big spenders:**

```sql
WITH totals AS (SELECT user_id, SUM(amount) AS spent FROM orders GROUP BY user_id)
SELECT user_id, spent, RANK() OVER (ORDER BY spent DESC) AS place
FROM totals WHERE spent > (SELECT AVG(spent) FROM totals)
```

This is laid out for the web page. On the command line a statement must be on one line.

**Swap a table with pandas, DuckDB or anything else that reads Parquet:**

```bash
./bloodrow shop.db export orders orders.parquet
./bloodrow other.db import orders orders.parquet
```

Import makes the table if it is not there. If it is, the rows must obey its rules. Dates, decimals and nested columns are refused rather than guessed at.

**Back up:**

```bash
./bloodrow shop.db backup shop-backup.db
```

**See what is inside:** `SHOW TABLES`, `SHOW COLUMNS FROM orders`, `SHOW CONSTRAINTS`, `SHOW INDEXES`, `SHOW STATISTICS`.

**Use it from a program.** Start `./bloodrow my.db`, write one statement per line, and read until `OK` or `ERR`. NULL is `\N`; backslash, tab and newline arrive as `\\`, `\t` and `\n`. The `Engine` class in [bench/bench.py](bench/bench.py) is a small working client.

### Try it on real data

About 1.4 million rows of flights, weather, penguins, CO₂ and New York taxis. This needs [uv](https://docs.astral.sh/uv/), about 200 MB of disk and 1.2 GB of memory:

```bash
uv run --no-project --with duckdb python datasets/load.py
python3 site/server.py
```

The page then offers **Compare with SQLite** on any question, and an **Evals** tab that runs all 29 checks. Sources and licences are in [datasets/README.md](datasets/README.md).

![The Evals tab: each question timed on Bloodrow and SQLite, with matching answers](docs/evals.png)

## How fast is it?

42 workloads, 100,000 rows, middle of the repeated runs, on a 4-core Linux cloud machine (x86-64). Every answer had to match SQLite's or the result was thrown out.

| | Bloodrow against SQLite |
|---|---|
| Average (geometric mean) | **1.8× faster** |
| Clearly faster, too close to call, clearly slower | 29, 5, 8 |
| File size | 0.8 MB against 5.3 MB |

| Where it wins | | Where it loses | |
|---|---|---|---|
| Finding rows by key | 6× faster | Opening the file | 12 to 17× slower |
| Updating or deleting by key | 4 to 6× faster | Every order of one user, by index | 7.5× slower |
| Grouping into a few totals | 8× faster | Undoing a big transaction | 2× slower |

**DuckDB** is the fairer rival for analysis, and it wins there: about twice as fast as Bloodrow on the analytics group. It is far slower at single-row work, which it was not built for.

The numbers move with the machine. To run it on yours, see [Development](#development). The [full report](bench/results/report.html) has every workload; download it, or open it from the Benchmarks tab.

**It is not a like-for-like win.** Bloodrow keeps everything in memory and does far less than either rival. Read it as a sign that the approach holds up, not as a reason to switch.

![The Benchmarks tab](docs/benchmarks.png)

## How it works

```mermaid
flowchart LR
  A[SQL line] --> B[Parser] --> C[Planner:<br/>key, index or full read] --> D[Join, group, sort]
  D <--> M[(Tables and indexes<br/>in memory)]
  D -->|writes| F[(One file:<br/>packed tables, then recent changes)]
  F -->|flushed to disk, then OK| G[Answer]
  F -->|unpacked on opening| M
```

Think of a restaurant. The end of the file is the order pad: nothing is confirmed until it is written down. The tables in memory are the kitchen whiteboard: quick to read, and rebuilt from the pad if someone wipes it.

Every so often, and on closing, the file is repacked: each column is stored together, numbers as the difference from the one before, then compressed. If a crash leaves the end of the file half-written, Bloodrow cuts it off, says so, and keeps the cut bytes beside the database.

```text
engine/     the database, in Blood
site/       the web page and its local server
tests/      checks against SQLite, PyArrow and DuckDB
bench/      the benchmark suite, and saved results
datasets/   downloads public data to query
docs/       pictures for this page
AGENTS.md   design notes, decisions and traps, for people and coding agents
```

## Settings

There are none: no config file and no environment variables. The database is whichever file you name. The site uses port 8765 and keeps its demo in `site/data/`; to open your own file instead, run `python3 site/server.py my.db`.

## Development

```bash
./test.sh
```

That builds, then runs every check in about half a minute. It also needs:

1. **uv**, which fetches PyArrow and DuckDB for the Parquet check.
2. **SQLite's library**, to compare against: `brew install sqlite` on a Mac, `apt install libsqlite3-dev` on Debian or Ubuntu.

| Check | What it proves |
|---|---|
| `blood test` | Parsing, file format, and a simulated disk that loses power before and after every write |
| `tests/check.py` | Random statements give SQLite's answers, and `kill -9` mid-write loses nothing confirmed |
| `tests/check_integrity.py` | Schema rules accept and refuse exactly what SQLite's do |
| `tests/check_parquet.py` | Files swap cleanly with PyArrow and DuckDB |
| `tests/test_bench.py` | The benchmark itself catches wrong, slow and lossy engines |
| `site/test_server.py` | The site, its limits, and that other websites cannot reach it |

To run the benchmarks yourself (about 6 minutes, on an otherwise idle computer):

```bash
python3 bench/bench.py suite bloodrow=./bloodrow --duckdb --html report.html
```

Read [AGENTS.md](AGENTS.md) before changing the engine.

**Releasing or deploying:** the build makes one program, `./bloodrow`, which you can copy to another computer of the same kind. There is nothing to deploy: the site is for your own machine, has no log-in, and should not be put on a network.

## Troubleshooting

| You see | Do this |
|---|---|
| `another process has this database open` | Only one program can open a file at a time. Stop the site, or the other `bloodrow` |
| `not a Bloodrow database` | The file is something else, or was made by a build from before v0.1.0 |
| `the end of … was damaged or half-written` | A crash or power cut interrupted the last write. The database is usable, and the message names the file holding the cut bytes |
| `Blood has no compiler for …` | Only the systems under [Quick start](#quick-start) are supported. Intel Macs and Windows are not |
| The build cannot find a C compiler | `xcode-select --install` on a Mac, `apt install clang` on Debian or Ubuntu |
| `the SQLite yardstick needs Homebrew's build` | `brew install sqlite`. Apple's own copy skips part of saving to disk, so it is not a fair comparison |
| `Address already in use` | Something is already on port 8765, most likely another copy of the site |

## Limits

1. The whole database must fit in memory, and one program uses it at a time.
2. There are no users, passwords or encryption.
3. Not supported: subqueries that use the query around them, `WITH RECURSIVE`, `ROWS BETWEEN`, right and full joins, `ALTER TABLE`, dates, and keys or indexes over several columns.
4. The file format may change between versions. To move data to a new version, export it to Parquet first.
5. A real power cut has not been tried, only simulated ones and killed processes.

## What might come next

Moving to a newer Blood, dates, subqueries that use the query around them, faster opening, and reading by column to close the gap with DuckDB. The reasoning is in [AGENTS.md](AGENTS.md#if-there-is-a-v020).

## Licence and thanks

[MIT](LICENSE). Bloodrow was built with a lot of help from Claude, Anthropic's coding agent.

- [Blood](https://github.com/anomalyco/blood), by Anomaly, is downloaded by the build and not included here.
- The web page includes [CodeMirror](https://codemirror.net/) (MIT) and the fonts Anton, Inter and JetBrains Mono (SIL Open Font License). Their licences are in [site/vendor/LICENSES.txt](site/vendor/LICENSES.txt).
- [SQLite](https://sqlite.org/) and [DuckDB](https://duckdb.org/) set the standard it is measured against.
