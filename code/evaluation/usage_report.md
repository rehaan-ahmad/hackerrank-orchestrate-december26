# Token Usage and Cost Analysis — full scored run

Run: `python3 code/main.py all` over the 500 scored requests in `dataset/marketing_requests.csv`.

The planner is a deterministic, standard-library-only program. It calls no model and no API, so every token and cost total for this run is zero.

| Provider | Model | Calls | Input tokens | Output tokens | Cost (USD) |
| --- | --- | --- | --- | --- | --- |
| none | none (deterministic planner) | 0 | 0 | 0 | 0.00 |
| **Total** | | **0** | **0** | **0** | **0.00** |

- Provider: none. No provider is configured, contacted, or required.
- Model: none. `code/planner.py` derives each decision from `dataset/*.sqlite` and the request text; there is no prompt or model configuration file to ship.
- Calls: 0 across 500 requests (0.00 calls per request).
- Input tokens: 0. Output tokens: 0. Total tokens: 0 (average 0.00 tokens per request across the 500 scored requests).
- Estimated total cost: $0.00. Estimated cost per request: $0.00.
- No per-model breakdown is needed: no provider or model is used, and there is no sampling or nondeterminism to reproduce.
- Reproducibility: rerunning the command reproduces `output.csv` byte for byte (sha256 `c373fdb76bb257c223f176c00e37aa48212c8fe6a7c1e36e2b16f0aad6b3f150`, 500 rows), so no sampling or provider nondeterminism affects the submission.
