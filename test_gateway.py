import json, os, threading, unittest, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
os.environ.update(PRISM_DB=":memory:", LOCAL_EMBED="1", JUDGE="0")
import gateway as g

class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200); self.end_headers()
        usage = {"prompt_tokens": 10, "completion_tokens": 5}
        if body.get("stream"):
            chunk = {"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}], "usage": usage}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())
        else:
            self.wfile.write(json.dumps({"model": body["model"], "usage": usage, "choices": [
                {"message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}]}).encode())

def serve(handler):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{s.server_port}"

g.Handler.log_message = lambda *a: None
mock, url = serve(Mock), serve(g.Handler)
for p in g.CFG["providers"].values(): p["base_url"] = mock

def call(text, key="prism-sk-search-1a2b3c", model="fast", **extra):
    body = {"model": model, "messages": [{"role": "user", "content": text}], **extra}
    req = urllib.request.Request(url + "/v1/chat/completions", json.dumps(body).encode(), {"Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(req) as r: return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e: return e.code, e.headers, e.read()

class T(unittest.TestCase):
    def test_cost(self): self.assertAlmostEqual(g.cost("openai/gpt-4o-mini", 1_000_000, 1_000_000), 0.75)
    def test_limiter_is_race_safe(self):
        with ThreadPoolExecutor(20) as ex: self.assertEqual(sum(ex.map(lambda _: g.rate_ok("t", 5), range(100))), 5)
    def test_allowlist_and_auth(self):
        self.assertEqual(call("x", "prism-sk-free-7g8h9i", "smart")[0], 403)
        self.assertEqual(call("x", "nope")[0], 401)
    def test_cache_hit_and_tenant_scope(self):
        self.assertEqual(call("reset my password")[1]["x-prism-cache"], "miss")
        self.assertEqual(call("How do I reset my password?")[1]["x-prism-cache"], "hit")
        self.assertEqual(call("reset my password", "prism-sk-research-demo")[1]["x-prism-cache"], "miss")
    def test_budget(self):
        key = "prism-sk-budget-demo-0j1k2l"
        self.assertEqual(call("a", key)[0], 200); self.assertEqual(call("b", key)[0], 402)
    def test_routing(self):
        self.assertEqual(g.heuristic("Prove sqrt(2) is irrational")[0], "smart")
        self.assertEqual(g.heuristic("Who is on shift? " + "Asha, Monday. " * 200)[0], "fast")
    def test_stream(self): self.assertIn(b"[DONE]", call("stream please", stream=True)[2])
    def test_failover(self):
        g.DOWN.add("alpha")
        try: self.assertEqual(call("failover check")[1]["x-prism-fallback"], "true")
        finally: g.DOWN.clear()

if __name__ == "__main__": unittest.main()
