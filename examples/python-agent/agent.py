"""A tiny "support agent" that emits one trace you can open in the dashboard.

Run it against the local stack::

    make dev            # terminal 1: Postgres/SQLite + API + worker + dashboard
    make example        # terminal 2: this script

Then open http://localhost:3000/traces - the trace below is listed there, and
http://localhost:3000/traces/<id> shows the waterfall.

Nothing here calls a real model: the point is the *shape* of the telemetry
(two generations, a retrieval and a tool call), so the dashboard has something
realistic to render without a key for an LLM provider.
"""

from __future__ import annotations

import os
import random
import sys
import time
from typing import Any

import tracelab

#: Cheap stand-in for a model. Cost is computed by the SDK from the model name
#: and token usage, exactly as a real provider's response would be accounted.
MODEL = os.environ.get("TRACELAB_EXAMPLE_MODEL", "gpt-4o-mini")


def retrieve(question: str) -> list[str]:
    with tracelab.span("vector-search", type="retriever", input={"query": question}) as span:
        time.sleep(0.02)
        docs = [
            "Refunds are available within 30 days of purchase (policy/refunds.md).",
            "Orders ship from Rotterdam; delivery takes 2-4 business days (policy/shipping.md).",
        ]
        span.set_output({"documents": len(docs)})
        span.set_attribute("index", "support-docs")
    return docs


def call_model(prompt: str, *, name: str, answer: str) -> str:
    with tracelab.generation(name, model=MODEL, input=prompt) as gen:
        time.sleep(0.05)
        gen.set_usage(input=len(prompt.split()), output=42)
        gen.set_output(answer)
    return answer


def lookup_order(order_id: str) -> dict[str, Any]:
    with tracelab.span("get_order", type="tool", input={"order_id": order_id}) as span:
        time.sleep(0.03)
        if order_id.startswith("missing"):
            # A failing span is recorded as an error and re-raised: the SDK never
            # swallows your exception, it only records it.
            raise LookupError(f"order {order_id} not found")
        span.set_output({"status": "shipped", "eta_days": 2})
        return {"status": "shipped", "eta_days": 2}


def handle(question: str, order_id: str) -> str:
    retrieve(question)
    plan = call_model(f"Plan an answer for: {question}", name="plan", answer="look up the order")
    order = lookup_order(order_id)
    return call_model(
        f"Answer using plan={plan!r} and order={order}: {question}",
        name="draft",
        answer="Your order shipped and arrives in 2 days; refunds are open for 30 days.",
    )


def main(argv: list[str]) -> int:
    question = "Where is my order and can I still get a refund?"
    order_id = "ord_1042"
    if "--fail" in argv:
        # Same code path with a broken tool call: produces an error trace, which
        # is what the dashboard's error rate and status badge are for.
        order_id = "missing-1042"

    tracelab.init(
        api_key=os.environ.get("TRACELAB_API_KEY"),
        endpoint=os.environ.get("TRACELAB_ENDPOINT", "http://127.0.0.1:8787"),
        project=os.environ.get("TRACELAB_PROJECT", "default"),
    )

    with tracelab.trace(
        "support-agent",
        input={"question": question},
        tags=["example", "support"],
        metadata={"order_id": order_id},
        environment=os.environ.get("TRACELAB_ENV", "local"),
    ) as trace:
        try:
            answer = handle(question, order_id)
        except LookupError as exc:
            trace.set_output({"error": str(exc)})
            print(f"tool failed as expected: {exc}")
        else:
            trace.set_output({"answer": answer})
        finally:
            tracelab.score("answer_quality", round(random.Random(7).uniform(0.6, 0.95), 3))
            tracelab.score("answered", order_id == "ord_1042")
            trace_id = trace.id

    tracelab.flush()
    print(f"trace  : {trace_id}")
    print("traces : http://localhost:3000/traces")
    print(f"detail : http://localhost:3000/traces/{trace_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
