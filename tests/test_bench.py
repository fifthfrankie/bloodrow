"""The suite must catch bad engines, not only pass good ones. Run: python3 tests/test_bench.py"""
import io, contextlib, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check
from check import bench

PROXY = '''import subprocess, sys, time
mode, ref, db = sys.argv[1:]
p = subprocess.Popen([ref, db], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
for n, line in enumerate(sys.stdin.buffer):
    if mode == "lossy" and line.startswith(b"COMMIT") : line = b"ROLLBACK\\n"
    if mode == "slow": time.sleep(.0005)
    p.stdin.write(line); p.stdin.flush()
    while True:
        r = p.stdout.readline()
        if mode == "wrong" and r.startswith(b"=") and b"5" in r: r = r.replace(b"5", b"6")
        sys.stdout.buffer.write(r)
        if not r.startswith(b"="): break
    sys.stdout.buffer.flush()
p.stdin.close(); p.wait()
'''


def quiet(f, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return f(*a, **k)


ref = bench.reference()
bench.SCALES["small"] = 500
with tempfile.TemporaryDirectory() as d:
    proxy = Path(d) / "proxy.py"
    proxy.write_text(PROXY)
    cmd = lambda mode: f"{sys.executable} {proxy} {mode} {ref}"

    good = quiet(bench.run, ref, "small", 3) | dict(name="good")
    assert not any("error" in w for w in good["workloads"].values())
    wrong = quiet(bench.run, cmd("wrong"), "small", 1) | dict(name="wrong")
    assert "wrong answer" in wrong["workloads"]["sum_avg_min_max"]["error"]
    assert ("sum_avg_min_max", "FAILED") in [(r[0], r[5]) for r in bench.compare(good, wrong, 10)]
    slow = quiet(bench.run, cmd("slow"), "small", 3, "point_by_key")
    assert {r[5] for r in bench.compare(good, slow, 10) if r[0].startswith("point_by_key")} == {"slower"}
    assert "MISSING" in {r[5] for r in bench.compare(good, slow, 10)}
    assert quiet(check.check_sql, cmd("wrong"), 200) > 0
    assert quiet(check.check_crash, cmd("lossy"), 2) > 0
    page = bench.report.page([good, wrong])
    assert "wrong answer" in page and page.count("class='row'") == len(good["workloads"])
print("ok")
