"""Relationships in the real datasets (nycflights13), for the schema diagram.

They cannot be REFERENCES rules, because the data breaks them: some flights go to airports that are not listed.
Other databases record theirs with REFERENCES, which the server reads from SHOW CONSTRAINTS.
"""

LINKS = {
    "real": [
        ("flights", "carrier", "airlines", "carrier"),
        ("flights", "tailnum", "planes", "tailnum"),
        ("flights", "origin", "airports", "faa"),
        ("flights", "dest", "airports", "faa"),
        ("weather", "origin", "airports", "faa"),
    ],
}


def for_db(name, tables):
    """The declared links whose columns both exist in this database."""
    cols = {t["name"].lower(): {c["name"].lower() for c in t["columns"]} for t in tables}
    return [{"from_table": ft, "from_column": fc, "to_table": tt, "to_column": tc}
            for ft, fc, tt, tc in LINKS.get(name, [])
            if fc.lower() in cols.get(ft.lower(), set()) and tc.lower() in cols.get(tt.lower(), set())]
