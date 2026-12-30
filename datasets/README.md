# Real datasets to query

About 1.4 million rows of public data. Needs `./build.sh` first, `uv`, and SQLite (see the main README).

```bash
uv run --no-project --with duckdb python datasets/load.py
python3 datasets/queries.py                 # answers and timings
python3 site/server.py                         # browse, compare and run evals in the GUI
```

The data is downloaded, never committed. Dates become text, because Bloodrow has no date type. Opening the database takes about 1.2 GB of memory.

| Tables | Source | Licence |
|---|---|---|
| penguins | [palmerpenguins](https://github.com/allisonhorst/palmerpenguins) | CC0 |
| flights, airlines, airports, planes, weather | [nycflights13](https://github.com/tidyverse/nycflights13), via [Rdatasets](https://vincentarelbundock.github.io/Rdatasets/) | CC0 |
| co2 | [Our World in Data](https://github.com/owid/co2-data) | CC BY 4.0 |
| taxi (every third trip of January 2024) | [NYC TLC trip records](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) | NYC open data terms |
