# Python agent example

One file, no LLM provider needed: it emits a realistic trace (retrieval, plan,
tool call, answer, plus two scores) through the Python SDK so the dashboard has
something to show.

```bash
make dev                 # Postgres/SQLite + API + worker + dashboard
make example             # send a healthy trace
make example-fail        # send a trace whose tool call fails
```

Then open <http://localhost:3000/traces>.

Environment (all optional):

| variable | default | meaning |
| --- | --- | --- |
| `TRACELAB_ENDPOINT` | `http://127.0.0.1:8787` | API base URL |
| `TRACELAB_API_KEY` | - | project API key; `make dev` exports one for you |
| `TRACELAB_PROJECT` | `default` | project slug |
| `TRACELAB_EXAMPLE_MODEL` | `gpt-4o-mini` | model name used for cost accounting |
