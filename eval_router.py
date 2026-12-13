import json, sys, gateway as g
path = sys.argv[1] if len(sys.argv) > 1 else "data/routing_eval.jsonl"
ok = n = 0
for line in open(path):
    if not line.strip(): continue
    c = json.loads(line)

    prompt = c.get("prompt") or c["messages"][-1]["content"]
    want = next(c[k] for k in ("expected", "expected_tier", "tier", "label") if k in c)
    got, why = g.classify(prompt)
    n += 1; ok += got == want
    print(f"{'PASS' if got == want else 'FAIL'} {c.get('id', n)} expected={want} actual={got} {why}")
print(f"accuracy: {ok}/{n} = {ok/n:.0%}")
