Prism: LLM gateway and semantic cache
Python 3.10+, no packages to install. SQLite storage, OpenRouter upstream.

Run
export OPENROUTER_API_KEY=sk-or-...     # PowerShell: $env:OPENROUTER_API_KEY="sk-or-..."
python gateway.py                       # console: http://127.0.0.1:8080
python -m unittest test_gateway -v      # offline, no key needed
python eval_router.py data/routing_eval.jsonl
API
POST /v1/chat/completions (Bearer virtual key; model fast, smart, auto or a configured model)
GET /health, /admin/usage?key=&from=&to=, /admin/logs?key=&limit=, /admin/cache/stats
POST /admin/providers {"name":"alpha","down":true}
Errors: 401 invalid_api_key, 403 model_not_allowed, 429 rate_limited, 402 budget_exceeded, 502 providers_unavailable
Set ADMIN_TOKEN to protect /admin/*, especially before changing HOST.

Design
Routing: auto asks a small LLM judge; if it fails, keyword heuristics decide. The reason is logged.
Failover: retry 429, 5xx and timeouts with backoff, then the next provider. It happens only before the first byte.
Mid-stream failure: send a stream_interrupted event, then [DONE]; never splice another model in; do not cache.
Cache: scoped to key, parameters and earlier messages. Embeddings, or bag-of-words if unavailable. 24 h TTL; time-sensitive prompts skipped.
Accounting: rate limit and budget reservation are locked (single instance). Budget admits while spend is below the limit, so one request can overshoot.
Judge and embedding calls are not billed to tenants.
Mock providers (from the capstone repo)
python scripts/mock_provider.py --port 9001 --name alpha
python scripts/mock_provider.py --port 9002 --name beta
PRISM_CONFIG=config.mock.json python gateway.py
PowerShell: $env:PRISM_CONFIG="config.mock.json"; python gateway.py. With OPENROUTER_API_KEY set, the router judge and embeddings still use OpenRouter.

Verify
python scripts/smoke_test.py --url http://localhost:8080 --key prism-sk-search-1a2b3c --model fast
python scripts/load_test.py --url http://localhost:8080 --key prism-sk-free-7g8h9i --model fast --requests 30 --concurrency 10 --rpm-limit 10
Known limitations
Single instance: limits and provider toggles live in memory.
Offline bag-of-words matching misses many paraphrases.
Budget can be overshot by one admitted request.
The pack's data files are not loaded directly; values are copied into the config files.
Research key, budgets, mock prices and some limits are placeholders.
Open in IntelliJ IDEA
Install Python 3.10+, then the Python plugin (Settings > Plugins; "Python Community Edition" on the free edition).
File > Open this folder, then set a Python SDK under File > Project Structure.
Add OPENROUTER_API_KEY to the run configuration's environment variables. Never commit it.
Pick a configuration at the top right and press Run. If none appear, run the .py files directly.
Verification report
Copy data/ and scripts/ from the capstone repo into this folder, stop any running gateway, and run python verify.py.

Push to GitHub
Create an empty public repository, then:

git init && git add . && git commit -m "Prism gateway"
git branch -M main && git remote add origin <your-repo-url> && git push -u origin mainPrism: LLM gateway and semantic cache
Python 3.10+, no packages to install. SQLite storage, OpenRouter upstream.

Run
export OPENROUTER_API_KEY=sk-or-...     # PowerShell: $env:OPENROUTER_API_KEY="sk-or-..."
python gateway.py                       # console: http://127.0.0.1:8080
python -m unittest test_gateway -v      # offline, no key needed
python eval_router.py data/routing_eval.jsonl
API
POST /v1/chat/completions (Bearer virtual key; model fast, smart, auto or a configured model)
GET /health, /admin/usage?key=&from=&to=, /admin/logs?key=&limit=, /admin/cache/stats
POST /admin/providers {"name":"alpha","down":true}
Errors: 401 invalid_api_key, 403 model_not_allowed, 429 rate_limited, 402 budget_exceeded, 502 providers_unavailable
Set ADMIN_TOKEN to protect /admin/*, especially before changing HOST.

Design
Routing: auto asks a small LLM judge; if it fails, keyword heuristics decide. The reason is logged.
Failover: retry 429, 5xx and timeouts with backoff, then the next provider. It happens only before the first byte.
Mid-stream failure: send a stream_interrupted event, then [DONE]; never splice another model in; do not cache.
Cache: scoped to key, parameters and earlier messages. Embeddings, or bag-of-words if unavailable. 24 h TTL; time-sensitive prompts skipped.
Accounting: rate limit and budget reservation are locked (single instance). Budget admits while spend is below the limit, so one request can overshoot.
Judge and embedding calls are not billed to tenants.
Mock providers (from the capstone repo)
python scripts/mock_provider.py --port 9001 --name alpha
python scripts/mock_provider.py --port 9002 --name beta
PRISM_CONFIG=config.mock.json python gateway.py
PowerShell: $env:PRISM_CONFIG="config.mock.json"; python gateway.py. With OPENROUTER_API_KEY set, the router judge and embeddings still use OpenRouter.

Verify
python scripts/smoke_test.py --url http://localhost:8080 --key prism-sk-search-1a2b3c --model fast
python scripts/load_test.py --url http://localhost:8080 --key prism-sk-free-7g8h9i --model fast --requests 30 --concurrency 10 --rpm-limit 10
Known limitations
Single instance: limits and provider toggles live in memory.
Offline bag-of-words matching misses many paraphrases.
Budget can be overshot by one admitted request.
The pack's data files are not loaded directly; values are copied into the config files.
Research key, budgets, mock prices and some limits are placeholders.
Open in IntelliJ IDEA
Install Python 3.10+, then the Python plugin (Settings > Plugins; "Python Community Edition" on the free edition).
File > Open this folder, then set a Python SDK under File > Project Structure.
Add OPENROUTER_API_KEY to the run configuration's environment variables. Never commit it.
Pick a configuration at the top right and press Run. If none appear, run the .py files directly.
Verification report
Copy data/ and scripts/ from the capstone repo into this folder, stop any running gateway, and run python verify.py.

Push to GitHub
Create an empty public repository, then:

git init && git add . && git commit -m "Prism gateway"
git branch -M main && git remote add origin <your-repo-url> && git push -u origin main
