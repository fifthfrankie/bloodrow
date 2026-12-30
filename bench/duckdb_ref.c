// DuckDB behind the Bloodrow line protocol (see PROTOCOL in bench.py). It drives the library inside
// DuckDB's Python package, so there is nothing else to install. bench.py passes the two library paths.
#include <dlfcn.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t a, b, c; void *d; char *e; void *f; } Result;
typedef struct { uint32_t len; char head[4]; char *at; } Text;
enum { INT = 4, BIGINT = 5, DOUBLE = 11, HUGEINT = 16, VARCHAR = 17 };

#define NEED(ret, name, ...) static ret (*name)(__VA_ARGS__);
NEED(int, duckdb_open_ext, const char *, void **, void *, char **)
NEED(int, duckdb_connect, void *, void **)
NEED(int, duckdb_query, void *, const char *, Result *)
NEED(uint64_t, duckdb_column_count, Result *)
NEED(int, duckdb_column_type, Result *, uint64_t)
NEED(void *, duckdb_fetch_chunk, Result)
NEED(uint64_t, duckdb_data_chunk_get_size, void *)
NEED(void *, duckdb_data_chunk_get_vector, void *, uint64_t)
NEED(void *, duckdb_vector_get_data, void *)
NEED(uint64_t *, duckdb_vector_get_validity, void *)
NEED(void, duckdb_destroy_data_chunk, void **)
NEED(void, duckdb_destroy_result, Result *)
NEED(const char *, duckdb_result_error, Result *)
NEED(void, duckdb_disconnect, void **)
NEED(void, duckdb_close, void **)

static void put_text(const char *s, uint32_t n) {
  for (uint32_t i = 0; i < n; i++) switch (s[i]) {
    case '\\': fputs("\\\\", stdout); break;
    case '\t': fputs("\\t", stdout); break;
    case '\n': fputs("\\n", stdout); break;
    default: putchar(s[i]);
  }
}

static void put(int type, char *data, uint64_t r) {
  switch (type) {
    case INT: printf("%" PRId32, ((int32_t *)data)[r]); break;
    case BIGINT: printf("%" PRId64, ((int64_t *)data)[r]); break;
    case DOUBLE: printf("%.17g", ((double *)data)[r]); break;
    // SUM of whole numbers is 128 bits wide; every total here fits the lower 64.
    case HUGEINT: printf("%" PRId64, (int64_t)((uint64_t *)data)[2 * r]); break;
    case VARCHAR: { Text *t = (Text *)data + r; put_text(t->len <= 12 ? t->head : t->at, t->len); break; }
    default: fprintf(stderr, "duckdb_ref: unknown column type %d\n", type); exit(2);
  }
}

// DuckDB's INTEGER is 32 bits and its REAL is 4 bytes, so tables get the wider types SQLite and Bloodrow use.
static void widen(char *sql, char *out) {
  while (*sql) {
    if (!strncmp(sql, "INTEGER", 7)) { out = stpcpy(out, "BIGINT"); sql += 7; }
    else if (!strncmp(sql, "REAL", 4)) { out = stpcpy(out, "DOUBLE"); sql += 4; }
    else *out++ = *sql++;
  }
  *out = 0;
}

int main(int argc, char **argv) {
  if (argc != 4) { fprintf(stderr, "usage: duckdb_ref LIBPYTHON DUCKDB_LIBRARY DBFILE\n"); return 2; }
  void *lib = dlopen(argv[1], RTLD_NOW | RTLD_GLOBAL) ? dlopen(argv[2], RTLD_LAZY | RTLD_GLOBAL) : 0;
  if (!lib) { fprintf(stderr, "%s\n", dlerror()); return 2; }
#define FIND(name) if (!(*(void **)&name = dlsym(lib, #name))) { fprintf(stderr, "no " #name "\n"); return 2; }
  FIND(duckdb_open_ext) FIND(duckdb_connect) FIND(duckdb_query) FIND(duckdb_column_count) FIND(duckdb_column_type)
  FIND(duckdb_fetch_chunk) FIND(duckdb_data_chunk_get_size) FIND(duckdb_data_chunk_get_vector) FIND(duckdb_vector_get_data)
  FIND(duckdb_vector_get_validity) FIND(duckdb_destroy_data_chunk) FIND(duckdb_destroy_result) FIND(duckdb_result_error)
  FIND(duckdb_disconnect) FIND(duckdb_close)
  void *db, *con; char *why = 0;
  if (duckdb_open_ext(argv[3], &db, 0, &why) || duckdb_connect(db, &con)) { fprintf(stderr, "%s\n", why ? why : "cannot connect"); return 2; }
  char *line = 0, *wide = 0; size_t cap = 0;
  while (getline(&line, &cap, stdin) > 0) {
    char *sql = line;
    if (!strncmp(line, "CREATE TABLE", 12)) { wide = realloc(wide, 2 * strlen(line) + 1); widen(line, wide); sql = wide; }
    Result res;
    if (duckdb_query(con, sql, &res)) {
      printf("ERR ");
      for (const char *m = duckdb_result_error(&res); m && *m && *m != '\n'; m++) putchar(*m);
      putchar('\n');
    } else {
      bool rows = !strncmp(sql, "SELECT", 6);
      uint64_t cols = rows ? duckdb_column_count(&res) : 0;
      for (void *chunk; rows && (chunk = duckdb_fetch_chunk(res)); duckdb_destroy_data_chunk(&chunk)) {
        char *data[cols]; uint64_t *valid[cols]; int type[cols];
        for (uint64_t c = 0; c < cols; c++) {
          void *v = duckdb_data_chunk_get_vector(chunk, c);
          data[c] = duckdb_vector_get_data(v); valid[c] = duckdb_vector_get_validity(v); type[c] = duckdb_column_type(&res, c);
        }
        for (uint64_t r = 0, n = duckdb_data_chunk_get_size(chunk); r < n; r++) {
          putchar('=');
          for (uint64_t c = 0; c < cols; c++) {
            if (c) putchar('\t');
            if (valid[c] && !(valid[c][r / 64] >> (r % 64) & 1)) fputs("\\N", stdout); else put(type[c], data[c], r);
          }
          putchar('\n');
        }
      }
      puts("OK");
    }
    duckdb_destroy_result(&res);
    fflush(stdout);
  }
  duckdb_disconnect(&con);
  duckdb_close(&db);
  return 0;
}
