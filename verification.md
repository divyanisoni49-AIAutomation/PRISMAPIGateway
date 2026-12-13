## Notes
- Cache thresholds: search 0.92, free-tier 0.85. Method: word similarity (plus embeddings if a key is set).
- Pair A (req_cache_a1/a2) hits. Pair B (b1/b2) misses offline. Near-miss a3 misses (covered by a unit test).
- Router in this report: keyword rules. No misses, but the rules were written with the eval prompts visible, so accuracy on new prompts is likely lower.
- Latency: total request time minus upstream time, measured locally with mock providers.
- Limitations: single instance; weak paraphrase matching without embeddings.