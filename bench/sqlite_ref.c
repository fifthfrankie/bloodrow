// Reference engine: SQLite behind the Bloodrow line protocol (see PROTOCOL in bench.py).
#include <sqlite3.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void put_text(const char *s) {
  for (; *s; s++) switch (*s) {
    case '\\': fputs("\\\\", stdout); break;
    case '\t': fputs("\\t", stdout); break;
    case '\n': fputs("\\n", stdout); break;
    default: putchar(*s);
  }
}

int main(int argc, char **argv) {
  sqlite3 *db;
  if (argc != 2 || sqlite3_open(argv[1], &db)) { fprintf(stderr, "usage: sqlite_ref DBFILE\n"); return 2; }
  // fullfsync: on macOS plain fsync leaves data in the drive's cache, so commits would look falsely fast.
  if (sqlite3_exec(db, "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA fullfsync=1;", 0, 0, 0)) {
    fprintf(stderr, "%s\n", sqlite3_errmsg(db)); return 2;
  }
  char *line = 0; size_t cap = 0;
  while (getline(&line, &cap, stdin) > 0) {
    sqlite3_stmt *st = 0;
    int rc = sqlite3_prepare_v2(db, line, -1, &st, 0);
    while (rc == SQLITE_OK || rc == SQLITE_ROW) {
      rc = sqlite3_step(st);
      if (rc != SQLITE_ROW) break;
      putchar('=');
      for (int i = 0, n = sqlite3_column_count(st); i < n; i++) {
        if (i) putchar('\t');
        switch (sqlite3_column_type(st, i)) {
          case SQLITE_NULL: fputs("\\N", stdout); break;
          case SQLITE_FLOAT: printf("%.17g", sqlite3_column_double(st, i)); break;
          default: put_text((const char *)sqlite3_column_text(st, i));
        }
      }
      putchar('\n');
    }
    if (rc == SQLITE_DONE) puts("OK"); else printf("ERR %s\n", sqlite3_errmsg(db));
    sqlite3_finalize(st);
    fflush(stdout);
  }
  free(line);
  return sqlite3_close(db) != SQLITE_OK;
}
