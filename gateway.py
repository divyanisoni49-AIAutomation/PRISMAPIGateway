"""Prism: LLM gateway + semantic cache. Python 3.10+, standard library only."""
import collections, hashlib, json, math, os, re, sqlite3, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, os.getenv("PRISM_CONFIG", "config.json"))))
for n, p in CFG["providers"].items():
    p["base_url"] = os.getenv(f"{n.upper()}_BASE_URL", p["base_url"])
LOCK = threading.RLock()
DB = sqlite3.connect(os.getenv("PRISM_DB", os.path.join(HERE, "prism.db")), check_same_thread=False)
DB.row_factory = sqlite3.Row
DB.executescript("""
CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY, ts REAL, key TEXT, requested TEXT, provider TEXT,
 model TEXT, status INT, prompt_tokens INT, completion_tokens INT, cost REAL, cache TEXT, fallback INT,
 latency_ms INT, note TEXT);
CREATE TABLE IF NOT EXISTS cache(scope TEXT, text TEXT, vec TEXT, kind TEXT, response TEXT, ts REAL);
""")
HITS = collections.defaultdict(collections.deque)
RESERVED = collections.defaultdict(float)
DOWN = set()

class Err(Exception):
    def __init__(self, status, code, msg):
        super().__init__(msg); self.status, self.code = status, code

def cost(model, pt, ct):
    i, o = CFG["pricing_per_million"][model]
    return (pt * i + ct * o) / 1e6

def rate_ok(key, rpm, now=None):
    now = now or time.time()
    with LOCK:
        q = HITS[key]
        while q and q[0] <= now - 60: q.popleft()
        if len(q) >= rpm: return False
        q.append(now); return True

def spent(key):
    t = time.gmtime()
    start = time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, 0)) - time.timezone
    with LOCK:
        return DB.execute("SELECT COALESCE(SUM(cost),0) FROM logs WHERE key=? AND ts>=?", (key, start)).fetchone()[0]

def reserve(key, budget, estimate):
    with LOCK:  # check and reserve atomically
        if spent(key) + RESERVED[key] >= budget:
            raise Err(402, "budget_exceeded", "Monthly budget exhausted for this key")
        RESERVED[key] += estimate

def log(**row):
    with LOCK:
        DB.execute(f"INSERT INTO logs({','.join(row)}) VALUES({','.join('?'*len(row))})", list(row.values()))
        DB.commit()

def upstream(provider, path, body, timeout=None):
    if provider in DOWN: raise urllib.error.URLError("marked down by admin")
    p = CFG["providers"][provider]
    req = urllib.request.Request(p["base_url"] + path, json.dumps(body).encode(),
        {"Content-Type": "application/json", "Authorization": "Bearer " + os.getenv(p["key_env"], "")})
    return urllib.request.urlopen(req, timeout=timeout or CFG["timeout_s"])

def embed(text):
    if os.getenv("LOCAL_EMBED") != "1":
        try:
            with upstream(CFG.get("ai_provider", "alpha"), "/embeddings", {"model": CFG["embedding_model"], "input": text}, 8) as r:
                return "api", json.load(r)["data"][0]["embedding"]
        except Exception: pass
    stop = set("a an the is are was do does i my me can you please how what to of for in on".split())
    return "bow", collections.Counter(w.rstrip("s") for w in re.findall(r"\w+", text.lower()) if w not in stop)

def cosine(a, b):
    if isinstance(a, dict):
        dot = sum(v * b.get(k, 0) for k, v in a.items()); av, bv = a.values(), b.values()
    else:
        dot = sum(x * y for x, y in zip(a, b)); av, bv = a, b
    norm = math.sqrt(sum(x*x for x in av)) * math.sqrt(sum(x*x for x in bv))
    return dot / norm if norm else 0

VOLATILE = re.compile(r"\b(today|now|current(ly)?|latest|tonight|yesterday|tomorrow|this (week|month|year)|time|weather|price)\b", re.I)
HARD = {"proof": r"\b(prove|proof|theorem|irrational|induction)\b",
        "debugging": r"\b(debug|deadlock|race condition|memory leak|segfault|intermittent|root cause)\b",
        "design": r"\b(design|architect|trade-?offs?|distributed|consensus|scal(e|able))\b",
        "reasoning": r"\b(derive|optimi[sz]e|complexity|algorithm|step by step|why does)\b"}

def heuristic(prompt):
    head = prompt[:600]  # the instruction usually leads; pasted data follows
    hits = [n for n, rx in HARD.items() if re.search(rx, head, re.I)]
    return ("smart" if hits else "fast"), "heuristic:" + (",".join(hits) or "no hard signal")

def classify(prompt):
    if os.getenv("JUDGE", "1") == "1" and os.getenv("OPENROUTER_API_KEY"):
        try:
            ask = ("Rate the reasoning difficulty of the user task, ignoring its length. Lookups, extraction, "
                   "formatting and simple facts are fast. Proofs, debugging, design and multi-step reasoning "
                   "are smart. Reply with one word: fast or smart. Do not perform the task.")
            body = {"model": CFG["judge_model"], "max_tokens": 16, "temperature": 0, "messages": [
                {"role": "system", "content": ask}, {"role": "user", "content": prompt[:4000]}]}
            with upstream(CFG.get("ai_provider", "alpha"), "/chat/completions", body, 8) as r:
                word = json.load(r)["choices"][0]["message"]["content"].strip().lower()
            if word.startswith(("fast", "smart")):
                return ("smart" if word.startswith("smart") else "fast"), "judge:" + word
        except Exception: pass
    return heuristic(prompt)

def open_chain(chain, body):
    """Return (provider, model, response, first_line, fallback). Fails over before any byte is sent."""
    last = "no provider"
    for index, (provider, model) in enumerate(chain):
        for attempt in range(CFG["retries"]):
            try:
                r = upstream(provider, "/chat/completions", {**body, "model": model})
                first = r.readline() if body.get("stream") else r.read()
                if body.get("stream"):
                    while first and not first.startswith(b"data:"): first = r.readline()
                    if not first or b'"error"' in first: raise ValueError("bad stream")
                else:
                    json.loads(first)["choices"]
                return provider, model, r, first, index > 0
            except urllib.error.HTTPError as e:
                last = f"{provider} HTTP {e.code}"
                if e.code in (400, 413, 422): raise Err(400, "upstream_rejected", "Provider rejected the request")
                if e.code != 429 and e.code < 500: break
            except Exception as e:
                last = f"{provider} {type(e).__name__}"
                if provider in DOWN: break
            if attempt + 1 < CFG["retries"]: time.sleep(0.3 * 2 ** attempt)
    raise Err(502, "providers_unavailable", "All providers failed; last: " + last)

class Handler(BaseHTTPRequestHandler):
    def send(self, status, data, ctype="application/json", headers=None):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.head(status, ctype, {"Content-Length": str(len(raw)), **(headers or {})})
        self.wfile.write(raw)

    def head(self, status, ctype, headers):
        self.send_response(status); self.send_header("Content-Type", ctype)
        for k, v in headers.items(): self.send_header(k, v)
        self.end_headers()

    def admin_ok(self):
        token = os.getenv("ADMIN_TOKEN")
        return not token or self.headers.get("Authorization") == "Bearer " + token

    def do_GET(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/health": return self.send(200, {"status": "ok", "down": list(DOWN)})
        if u.path == "/":
            return self.send(200, open(os.path.join(HERE, "console.html"), "rb").read(), "text/html; charset=utf-8")
        if not self.admin_ok(): return self.send(401, {"error": "admin token required"})
        names = {k: v["name"] for k, v in CFG["keys"].items()}
        try:
            where, args = "ts>=? AND ts<=?", [float(q.get("from", 0)), float(q.get("to", 1e12))]
            limit = min(max(int(q.get("limit", 50)), 1), 500)
        except ValueError: return self.send(400, {"error": "bad from, to or limit"})
        if q.get("key"): where += " AND key=?"; args.append(names.get(q["key"], q["key"]))
        with LOCK:
            if u.path == "/admin/usage":
                sql = f"SELECT key, COUNT(*) requests, SUM(prompt_tokens) prompt_tokens, SUM(completion_tokens) completion_tokens, SUM(cost) cost FROM logs WHERE {where} GROUP BY key"
            elif u.path == "/admin/logs":
                sql = f"SELECT * FROM logs WHERE {where} ORDER BY id DESC LIMIT {limit}"
            elif u.path == "/admin/cache/stats":
                sql = "SELECT key, SUM(cache='hit') hits, SUM(cache='miss') misses FROM logs WHERE status=200 GROUP BY key"
                args = []
            else: return self.send(404, {"error": "not found"})
            rows = [dict(r) for r in DB.execute(sql, args)]
        self.send(200, rows)

    def do_POST(self):
        try:
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= 2_000_000: raise ValueError
                body = json.loads(self.rfile.read(size))
                assert isinstance(body, dict)
            except Exception: raise Err(400, "bad_request", "Body must be a JSON object under 2 MB")
            if self.path == "/admin/providers":
                if not self.admin_ok() or self.headers.get_content_type() != "application/json":
                    raise Err(401, "unauthorized", "Admin access required")
                (DOWN.add if body.get("down") else DOWN.discard)(body.get("name"))
                return self.send(200, {"down": list(DOWN)})
            if self.path != "/v1/chat/completions": raise Err(404, "not_found", "Unknown path")
            self.chat(body)
        except Err as e:
            self.send(e.status, {"error": {"code": e.code, "message": str(e)}})

    def chat(self, body):
        start = time.time()
        key = CFG["keys"].get(self.headers.get("Authorization", "").removeprefix("Bearer "))
        if not key: raise Err(401, "invalid_api_key", "Unknown virtual key")
        asked, name = body.get("model"), key["name"]
        row = dict(ts=start, key=name, requested=str(asked), status=500, prompt_tokens=0,
                   completion_tokens=0, cost=0.0, cache="miss", fallback=0)
        held = 0
        try:
            msgs = body.get("messages")
            if not isinstance(msgs, list) or not msgs or not all(isinstance(m, dict) for m in msgs):
                raise Err(400, "bad_request", "messages must be a non-empty list")
            direct = {m: [[p, m]] for chain in CFG["aliases"].values() for p, m in chain}
            if asked != "auto" and asked not in CFG["aliases"] and asked not in direct:
                raise Err(404, "unknown_model", "Unknown model or alias")
            allowed = asked in key["models"] or any(
                asked == m for a in key["models"] for _, m in CFG["aliases"].get(a, []))
            if not allowed: raise Err(403, "model_not_allowed", "Model not allowed for this key")
            if not rate_ok(name, key["rpm"]): raise Err(429, "rate_limited", "Requests per minute exceeded")
            text = msgs[-1].get("content")
            text = text if isinstance(text, str) else json.dumps(text)
            stream = bool(body.get("stream"))
            use_cache = key["cache"] and not VOLATILE.search(text) and not body.get("tools")
            vec = None
            if use_cache:
                context = {k: v for k, v in body.items() if k not in ("messages", "stream", "stream_options")}
                scope = hashlib.sha256(json.dumps([name, context, msgs[:-1], msgs[-1].get("role")], sort_keys=True).encode()).hexdigest()
                kind, vec = embed(text)
                with LOCK:
                    found = DB.execute("SELECT * FROM cache WHERE scope=? AND kind=? AND ts>?", (scope, kind, start - 86400)).fetchall()
                limit = key["threshold"] if kind == "api" else 0.75
                best = max(((1.0 if c["text"] == text else cosine(vec, json.loads(c["vec"])), c) for c in found),
                           key=lambda x: x[0], default=(0, None))
                if best[0] >= limit:
                    data = json.loads(best[1]["response"])
                    row.update(status=200, cache="hit", provider="cache", model=data.get("model"), note=f"similarity {best[0]:.3f}")
                    return self.reply(data, stream, {"x-prism-provider": "cache/" + str(data.get("model")),
                        "x-prism-cache": "hit", "x-prism-fallback": "false", "x-prism-cost-usd": "0"})
            alias = asked
            if asked == "auto":
                alias, row["note"] = classify(text)
                if alias not in key["models"]: alias = "fast"
                row["note"] = f"auto->{alias} ({row['note']})"
            chain = CFG["aliases"].get(alias) or direct[alias]
            limit_out = body.get("max_tokens", 1024)
            if not isinstance(limit_out, int) or limit_out < 1: raise Err(400, "bad_request", "max_tokens must be a positive integer")
            estimate = max(cost(m, len(json.dumps(msgs)) // 4, limit_out) for _, m in chain)
            reserve(name, key["budget"], estimate); held = estimate
            send = {**body, "max_tokens": limit_out}
            if stream: send["stream_options"] = {"include_usage": True}
            provider, model, r, first, fell = open_chain(chain, send)
            row.update(provider=provider, model=model, fallback=int(fell))
            headers = {"x-prism-provider": f"{provider}/{model}", "x-prism-cache": "miss",
                       "x-prism-fallback": str(fell).lower()}
            with r:
                if stream: data, ok, usage = self.pipe(r, first, headers, model)
                else:
                    data = json.loads(first); ok = True; usage = data.get("usage")
            answer = (data["choices"][0].get("message") or {}).get("content") or ""
            if usage: pt, ct = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
            else:
                pt, ct = len(json.dumps(msgs)) // 4, len(answer) // 4
                row["note"] = (row.get("note") or "") + " usage estimated"
            row.update(prompt_tokens=pt, completion_tokens=ct, cost=cost(model, pt, ct), status=200 if ok else 502)
            if use_cache and ok and answer and data["choices"][0].get("finish_reason") == "stop":
                with LOCK:
                    DB.execute("INSERT INTO cache VALUES(?,?,?,?,?,?)", (scope, text, json.dumps(vec), kind, json.dumps(data), start))
                    DB.commit()
            if not stream:
                self.reply(data, False, {**headers, "x-prism-cost-usd": f"{row['cost']:.8f}"})
        except Err as e:
            row.update(status=e.status, note=e.code); raise
        finally:
            with LOCK:
                RESERVED[name] -= held
                row["latency_ms"] = int((time.time() - start) * 1000); log(**row)

    def reply(self, data, stream, headers):
        if not stream: return self.send(200, data, headers=headers)
        self.head(200, "text/event-stream", headers)
        choice = data["choices"][0]
        chunk = {"object": "chat.completion.chunk", "model": data.get("model"), "choices": [
            {"index": 0, "delta": choice["message"], "finish_reason": "stop"}]}
        self.wfile.write(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())

    def pipe(self, r, line, headers, model):
        parts, usage, finish, done, client = [], None, None, False, True
        self.head(200, "text/event-stream", headers)
        def write(b):
            nonlocal client
            if client:
                try: self.wfile.write(b); self.wfile.flush()
                except OSError: client = False  # keep reading so usage is still metered
        try:
            while line:
                if line.startswith(b"data:"):
                    payload = line[5:].strip()
                    if payload == b"[DONE]": done = True; break
                    j = json.loads(payload)
                    if j.get("error"): break
                    usage = j.get("usage") or usage
                    for c in j.get("choices") or []:
                        parts.append((c.get("delta") or {}).get("content") or "")
                        finish = c.get("finish_reason") or finish
                    write(line.rstrip() + b"\n\n")
                line = r.readline()
        except Exception: pass
        if not done:  # never splice a second provider into a half-sent answer
            write(b'data: {"error":{"code":"stream_interrupted"}}\n\n')
        write(b"data: [DONE]\n\n")
        data = {"object": "chat.completion", "model": model, "usage": usage, "choices": [
            {"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": "".join(parts)}}]}
        return data, done, usage

if __name__ == "__main__":
    host, port = os.getenv("HOST", "127.0.0.1"), int(os.getenv("PORT", 8080))
    print(f"Prism on http://{host}:{port}")
    ThreadingHTTPServer((host, port), Handler).serve_forever()
