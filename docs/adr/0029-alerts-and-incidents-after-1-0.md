# ADR-0029 — Alerts and incidents move after 1.0

**Status:** Accepted, amended 2026-12-27 (alerts shipped in v0.8.0; incidents remain post-1.0) · **Date:** 2026-12-27 · **Amends:** PRODUCT_SPECIFICATION M12, §14 · old ROADMAP v0.4.0
**Relates to:** ADR-0012 (three-valued verdicts), ADR-0014 (evidence-first diagnosis)

## Context

M12 (alerting) and incident management were scheduled inside the 0.x line: rules,
windows, cooldowns, `min_samples` guards, signed webhooks, retries, and an
incident lifecycle grouping alert storms.

Alerting is the feature with the worst failure mode in the product: **a false
alert destroys trust faster than a missing one**. Its value depends entirely on
artifacts that do not exist yet — trustworthy metric coverage (v0.5.0), honest
error attribution (v0.6.0), and a fault-injection benchmark that proves the
gate does not fire on a control run (v0.7.0). Building paging before the
thresholds have been measured against a benchmark means choosing numbers by
intuition and shipping them to someone's phone at 03:00.

There is also a hard dependency cost: alerts need a scheduler, durable Webhook
delivery with signatures and retries, and an incident model. That is a subsystem,
not a feature, and it competes directly with the evaluation loop the product is
judged on.

## Decision

**Alerts, alert events and incidents ship after 1.0.** In this line:

1. M12's requirements are retained in the spec but marked `Rel: post-1.0`, and
   §12.2 ("deferred beyond v1.0.0") gains the row.
2. The `alerts`, `alert_events` and `incidents` tables stay designed in
   `DATABASE_SCHEMA.md` with delivery `post-1.0` (ADR-0028); no migration creates
   them before then.
3. `alerting` remains a module in ARCHITECTURE.md's map so the boundary is not
   lost, annotated as designed-not-scheduled.
4. What replaces it in 1.0 for the "tell me when it breaks" need:
   - **v0.7.0** the CI gate on a schedule (a cron job that runs `tracelab gate`
     and exits non-zero is the first alerting primitive, and it is honest),
   - **v0.9.0** operator metrics on `/metrics` plus documented Prometheus rules
     that the operator owns.
5. A diagnosis (v0.6.0) may still be opened and read; nothing *pages*.

## Consequences

**Good**

- Thresholds get chosen against a benchmark instead of a hunch, after 1.0.
- The 0.x line keeps its scope: targets → tracing → metrics → attribution →
  benchmark/gate → hardening.
- Operators get an honest interim path (scheduled gate + Prometheus rules) that
  does not pretend to be an alerting product.

**Bad, and accepted**

- A 1.0 release with no built-in alerting is a real product gap, and the README
  must say so rather than letting users discover it.
- The jobs table ships early and its `alert_evaluate` / `webhook_deliver` kinds
  stay unused for several releases; the enum values are documented as reserved.
- Post-1.0 adds a webhook delivery subsystem to an otherwise frozen 1.0 surface;
  the API is path-versioned for exactly this reason.

**Revisit trigger**

If a design partner is blocked on paging before 1.0, the honest answer is the
scheduled gate plus their own pager, not an early build of M12.

## Alternatives considered

- **Ship alerting at v0.4.0 as planned.** Rejected: it would sit on unmeasured
  thresholds and would pull scheduler + webhook work into the middle of the
  evaluation line.
- **Ship a minimal "webhook on failed run" now.** Rejected: it is 20% of the
  subsystem and 100% of the operational surface (signatures, retries, dedupe,
  cooldown), with none of the trustworthiness.
- **Prometheus only, no alerting ever.** Rejected: alert rules with evidence
  links are a genuine differentiator once the evidence layer exists.

## Amendment (2026-12-27, v0.9.0 RC review)

Alerts (M12) shipped in v0.8.0 — rules, windowed evaluation, signed webhooks
with retries, sealed signing secrets — ahead of this decision, which the
evidence layer (deterministic metrics, calibration) no longer blocks.
**The incident half of this ADR stands:** incident lifecycle/storm grouping
remains post-1.0. The reasoning above should be read as applying to
incidents, and to alerts only as history. Delivery-failure observability is
tracked separately (issue #50, gap G13 in `docs/security/gaps.md`).
