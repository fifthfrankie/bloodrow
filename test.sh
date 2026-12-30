#!/bin/sh
# Builds, then runs every check. Needs SQLite's library and uv (see README.md).
set -eu
cd "$(dirname "$0")"
./build.sh
(cd engine && ../.toolchain/blood-0.0.26/blood test)
python3 tests/check.py --engine ./bloodrow
python3 tests/check_integrity.py
uv run --no-project --with pyarrow --with duckdb python tests/check_parquet.py
python3 tests/test_bench.py
python3 site/test_server.py
echo "every check passed"
