"""Run tests, smoke test, load test and routing eval; write the real output to VERIFICATION.md."""
import os, sqlite3, statistics, subprocess, sys, tempfile, time

need = ["scripts/mock_provider.py", "scripts/smoke_test.py", "scripts/load_test.py", "data/routing_eval.jsonl"]
missing = [f for f in need if not os.path.exists(f)]
if missing:
    sys.exit("Copy these from the capstone repo first: " + ", ".join(missing))

py, url = sys.executable, "http://localhost:8080"
db = os.path.join(tempfile.mkdtemp(), "verify.db")
env = {**os.environ, "PRISM_CONFIG": "config.mock.json", "PRISM_DB": db, "PORT": "8080"}
servers = [subprocess.Popen([py, "scripts/mock_provider.py", "--port", p, "--name", n])
           for n, p in (("alpha", "9001"), ("beta", "9002"))]
servers.append(subprocess.Popen([py, "gateway.py"], env=env))
report = ["# Verification report", time.strftime("Generated %Y-%m-%d %H:%M")]

def step(title, args, environment=None):
    try:
        r = subprocess.run([py, *args], capture_output=True, text=True, timeout=600, env=environment)
        out, code = r.stdout + r.stderr, r.returncode
    except subprocess.TimeoutExpired:
        out, code = "timed out", 1
    print(title, "exit", code)
    report.append(f"## {title} (exit {code})\n```\n{out.strip()}\n```")

try:
    time.sleep(2)
    if any(s.poll() is not None for s in servers):
        sys.exit("A server failed to start. Stop anything using ports 8080, 9001 or 9002.")
    step("Unit tests", ["-m", "unittest", "test_gateway"])
    step("Smoke test", ["scripts/smoke_test.py", "--url", url, "--key", "prism-sk-search-1a2b3c", "--model", "fast"])
    step("Load test", ["scripts/load_test.py", "--url", url, "--key", "prism-sk-free-7g8h9i", "--model", "fast",
                       "--requests", "30", "--concurrency", "10", "--rpm-limit", "10"])
    step("Routing eval", ["eval_router.py"])
    con = sqlite3.connect(db)
    rows = con.execute("SELECT key, COUNT(*), SUM(prompt_tokens+completion_tokens), SUM(cost) FROM logs GROUP BY key").fetchall()
    ms = sorted(r[0] for r in con.execute("SELECT latency_ms FROM logs WHERE status=200"))
    report.append("## Accounting totals (key, requests, tokens, USD)\n" + "\n".join(f"- {r}" for r in rows))
    if ms:
        report.append(f"## Total gateway latency\np50 {statistics.median(ms)} ms, p95 {ms[int(.95 * (len(ms) - 1))]} ms")
    open("VERIFICATION.md", "w").write("\n\n".join(report) + "\n")
    print("Wrote VERIFICATION.md")
finally:
    for s in servers: s.terminate()
