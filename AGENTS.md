# Notes for whoever works on Bloodrow next

Read this first. It holds what the code cannot tell you. [README.md](README.md) is for users; this is for people and coding agents changing the code. `CLAUDE.md` only points here.

## What it is, and why

A small SQL database written in [Blood](https://github.com/anomalyco/blood), a pre-alpha systems language. The question behind it: how good a database can you write in a language a few weeks old, if every claim is measured against SQLite and DuckDB?

- **In scope:** one user, one file, data that fits in memory, everyday SQL, correct answers, honest benchmarks, and a local web page to try it on.
- **Out of scope:** data larger than memory, several users at once, a network server, access control. Each is a redesign, not a feature.
- It is an experiment. Never tell anyone to keep real data in it.

## Where it stands (v0.1.0, December 2026)

Everything in the README works and is checked by `./test.sh`. Nothing is half-built. The project was then set aside, not abandoned mid-change.

## Map

| Path | Job |
|---|---|
| `engine/src/main.blood` | Command line, the line protocol, `export`, `import`, `backup` |
| `engine/src/sql.blood` | Tokens and parser. `parse` returns a `Parsed`: a statement plus its subqueries |
| `engine/src/engine.blood` | Tables, indexes, name binding, queries, rules, rollback. The biggest file by far |
| `engine/src/log.blood` | The file format, commit, recovery, packing |
| `engine/src/pack.blood` | A table as compressed columns |
| `engine/src/parquet.blood` | Parquet reader and writer, by hand |
| `engine/src/value.blood` | `Value`, its ordering, and how it is written |
| `engine/src/*_tests.blood` | Unit tests, including simulated power cuts |
| `tests/check.py` | Thousands of random statements against SQLite, and `kill -9` mid-write |
| `tests/check_integrity.py` | Schema rules, catalogue, backup, and random writes against SQLite's rules |
| `tests/check_parquet.py` | Files swapped with PyArrow and DuckDB |
| `tests/test_bench.py` | Proves the benchmark catches wrong, slow and lossy engines |
| `bench/bench.py` | 42 workloads. Also home of `Engine`, the Python driver every test uses |
| `bench/sqlite_ref.c`, `duckdb_ref.c` | SQLite and DuckDB behind the same line protocol |
| `bench/results/` | The published numbers. The site's Benchmarks tab reads them |
| `site/server.py` | Local web server, standard library only, one engine process at a time |
| `site/index.html` | The whole page: no framework, no build step |
| `site/links.py` | Relationships in the example datasets, for the schema diagram |
| `site/vendor/` | CodeMirror bundle and fonts, with licences, so the page loads nothing from outside |
| `datasets/` | Downloads about 1.4 million rows of public data, and the questions asked of it |

## Commands

```bash
./build.sh        # downloads the pinned compiler into .toolchain/ the first time, then builds ./bloodrow
./test.sh         # every check, about a minute
(cd engine && ../.toolchain/blood-0.0.26/blood check)     # types only, quick
(cd engine && ../.toolchain/blood-0.0.26/blood test)      # unit tests only
python3 tests/check.py --engine ./bloodrow --fuzz 20000 --kills 100    # before touching storage or the planner
python3 site/server.py                                     # http://127.0.0.1:8765
```

`blood guide` and `blood guide list` print the language's own offline documentation. Use them: Blood changes fast and is too new to know from memory.

### Did a change make it slower?

```bash
python3 bench/bench.py run before --engine ./bloodrow --scale medium --save /tmp/before.json    # on the old build
python3 bench/bench.py run after  --engine ./bloodrow --scale medium --save /tmp/after.json     # on the new one
python3 bench/bench.py compare /tmp/before.json /tmp/after.json
```

A change counts only if it is over 10% and the two sets of runs do not overlap. Compare runs from the same machine only.

## How it works

1. **The protocol.** One SQL statement per line in. Rows come back as `=a<TAB>b`, then `OK` or `ERR message`. NULL is `\N`; backslash, tab and newline are escaped. `OK` after a write means it is on the disk. The site, tests and benchmarks all speak only this, so any program that speaks it can be tested in Bloodrow's place.
2. **Storage.** Every table is in memory: a B-tree of rows by key, plus B-tree indexes. The file is an 8-byte mark, one frame of packed tables, then one frame per commit since. A frame carries its length and two CRC-32C checksums.
3. **Commit.** Changes collect in `db.redo`, are appended as one frame and flushed to the disk, and only then acknowledged.
4. **Opening.** Unpack, then replay the later frames. A damaged last frame is cut off, reported, and its bytes kept beside the file as `NAME.cut1`. Damage with good data after it is refused.
5. **Packing.** The file is rewritten in packed form when changes outnumber rows, or on closing once enough have built up. The swap is atomic.
6. **Undo.** Every row change goes on `db.undo` with its old value. A failed statement unwinds to where it began, `ROLLBACK` to the start.
7. **Schema rules.** `Db.check_rules` runs after each write and reads `db.undo` to check only the rows that statement changed. `UNIQUE` on a column is a unique index with an empty name. `CHECK` is kept as SQL text and parsed again on use.
8. **Subqueries.** The parser numbers them so each comes after the ones it reads. `Db.fill` runs them in order into temporary tables at the end of `db.tables`, from `db.base`, and they are dropped when the statement ends. That is why correlated subqueries do not work.
9. **Indexes are lazy.** After opening, an index is built only once four queries have wanted it (`ASKS`), because building costs about 16 table reads. Rule checks build the ones they need at once.

## Decisions, and why

| Decision | Reason |
|---|---|
| Everything in memory | Far simpler, and quick. The price is memory and data size |
| Stricter than SQLite: wrong types, integer overflow and ungrouped columns are errors | A refused query is better than a guessed answer |
| SQLite is the judge | Every random test and benchmark answer must match it. A fast wrong answer fails |
| Our own file format, not Parquet | Parquet cannot change one row without rewriting much of the file. It is for import and export |
| Import and export are command-line actions, not SQL | So a query can never read or write other files |
| The site is plain HTML served by Python | An earlier copy written in Blood for WebAssembly was removed: it needed a second toolchain and lagged behind |
| No MovieLens in the example data | Its licence forbids redistribution, and its server's certificate fails on some Linux systems |
| Compiler version and checksum pinned in `build.sh` | Blood has no backward compatibility before 1.0 |

## Working rules

In order: when two conflict, the higher one wins.

1. Correct first. Wrong answers and lost commits are the only unforgivable bugs.
2. Show it running and measured, not described. New SQL needs a random test against SQLite, in `tests/check.py`.
3. Useful beats decorative, on the page and in the code.
4. One product: replace a thing instead of keeping two.
5. Prefer the standard library. Python here has no packages to install; `uv` fetches PyArrow and DuckDB for the few scripts that compare with them.

Style: comments say why, not what. A known shortcut is marked `shortcut: <the limit>, <when to upgrade>`; `grep -rn "shortcut:"` lists them. User-facing text is plain British English.

## Traps

- **SQLite on macOS:** Apple's own build skips the full disk flush, which makes it look about ten times faster at commits. `bench.py` insists on Homebrew's.
- **SQLite before 3.46** stores `-0.0` as `0` and rounds `0.49999999999999994` up to 1. The tests avoid both, so they pass on older Linux versions.
- **DuckDB on macOS** does not flush the drive's cache, so the benchmark leaves it out of the two commit workloads.
- **The size of `Expr` and `Value` matters.** Adding a big variant slows every query. Rare, large things go behind a `Vec`, as `Window` does.
- **Build with `--lto thin`**, as `build.sh` does. Without it, adding up a table is about 15% slower.
- **One process per database.** It is locked while open: stop the site before opening the same file by hand.
- **The engine has no SQL comments.** The site strips `--` before sending.
- **The compiler version is written in** `build.sh`, `test.sh` and `engine/package.blood`. To upgrade, read Blood's `UPGRADE.md` for that release, change all three and the checksums, then run `./test.sh`.
- **`site/vendor/editor.js`** is one minified module bundled from the npm packages and versions in `LICENSES.txt`. How it was built was not recorded; any bundler will do, as long as it exports `basicSetup`, `EditorView`, `Compartment`, `sql`, `syntaxHighlighting` and `classHighlighter`.

## Known gaps and accepted debt

- No correlated subqueries, `WITH RECURSIVE`, window frames (`ROWS BETWEEN`), `RIGHT` or `FULL JOIN`, `ALTER`, `INSERT ... SELECT`, `DROP INDEX`, or dates. Few functions: `ROUND`, `SUBSTR` and the aggregates.
- Keys, indexes and `UNIQUE` cover one column each. No `ON DELETE CASCADE`.
- Deleting a parent row reads the whole child table, index or not.
- A real power cut was never tried: only `kill -9`, and a simulated disk that fails at every write.
- Blood's ownership checker has known gaps, so memory bugs are possible in code that compiles.
- `engine.blood` is about 2,200 lines. Splitting the query half from the write half is the obvious cut.

## If there is a v0.2.0

1. **Move to the newest Blood** first. It will have changed most, and everything else sits on it.
2. **Dates**: a type, comparisons, and import from Parquet. The real datasets needed them most.
3. **Correlated subqueries**, the largest gap in everyday SQL.
4. **Faster opening.** Most of it is rebuilding rows in memory, not reading the file.
5. **Column-wise scans** for totals, where DuckDB is still well ahead.

Ideas that were set aside: the engine as WebAssembly, running in the page with no server; and part of it in Rattle, dropped because its compiler needs more memory than the development machine had.

## Releasing

1. Set the version in `engine/package.blood`.
2. Run `./test.sh`, then the full benchmark (about 6 minutes, on an otherwise idle machine):
   `python3 bench/bench.py suite "Bloodrow vX.Y.Z=./bloodrow" --duckdb --dir bench/results --html bench/results/report.html`
3. Delete the older `bloodrow-*` results, and update the README's numbers.
4. Merge to `main`, wait for CI, then tag `vX.Y.Z` and write the release notes. Releases are source only.

## Picking it up

1. `./test.sh` on a fresh clone. If the compiler will not download or run, see the first item under v0.2.0.
2. `python3 site/server.py`, load the sample data, and look at each tab.
3. Read `main.blood`, then `log.blood`, then `Db.run` and `Db.select` in `engine.blood`.
4. Pick from the v0.2.0 list, and write the SQLite comparison before the code.
