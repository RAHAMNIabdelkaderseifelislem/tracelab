# TraceLab Python SDK

```bash
pip install -e ../../shared -e .
```

```python
import tracelab

tracelab.init(api_key="tl_...", project="prod", endpoint="http://127.0.0.1:8000")

with tracelab.trace("checkout") as t:
    t.set_input({"cart": 3})
    with tracelab.generation("plan", model="gpt-4o") as g:
        g.set_output("refund approved")
        g.set_usage(input=1200, output=300)
    tracelab.score("helpfulness", 0.9)

tracelab.flush()  # or tracelab.shutdown() at process exit
```

What the SDK guarantees:

- **It never breaks your application.** Every entry point swallows its own
  errors; a trace that cannot be exported is logged and dropped.
- **It never sends a secret.** Inputs, outputs and attributes are redacted
  in-process with the same policy the server uses.
- **It never invents a cost.** An unknown model reports no cost rather than 0.
- **Nesting is automatic.** `contextvars` track the open trace and span, so this
  works in threads and `asyncio` tasks without passing handles around.
