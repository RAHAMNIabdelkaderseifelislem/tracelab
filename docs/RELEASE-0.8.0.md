# Release 0.8.0 — Multi-turn, safety and users

Authoritative scope: the v0.8.0 definition — *multi-turn scenarios with
session ids and a bounded simulated user; adversarial packs that run only
against authorised targets; an MCP connector; login, roles, project-scoped
hashed keys and an audit log; retention with a dry run* — read together
with the roadmap's exit criteria (`ROADMAP.md` §v0.8.0), which this
release implements.

**Done when:** the role × route permission matrix is tested against the
live OpenAPI surface, cross-project access is denied everywhere, and the
demo agent's planted injection weakness is detected by the packs.

## What this release adds

1. **Users, roles, keys, audit (M16/M17, ADR-0031).** Org members with
   PBKDF2-hashed passwords and hashed server-side sessions (7-day TTL);
   project API keys with roles (HTTP-minted keys default to viewer;
   rotation revokes the predecessor); a central role matrix
   (`api/rbac.py`) enforced by an ASGI guard before body validation; and
   an audit log that records every successful mutation exactly once,
   written in the handler's own transaction, exportable as JSONL/CSV.
2. **Retention (M17).** Per-project keep-N-days windows for traces and
   runs, a dry run that counts deletable rows per table without deleting,
   and an apply that deletes children-first and is itself audit-logged.
   Audit events are never retention targets.
3. **Multi-turn runs.** Conversation-shaped dataset inputs (`messages`,
   `userTurns`, `sessionId`, `userGoal`) run turn-by-turn against the
   target under a bounded simulated user (scripted follow-ups, or an LLM
   user; hard cap 20 turns, LLM default 5, `[DONE]`/empty/error/stop
   phrases end the conversation). Connectors gain
   `{{messages}}`/`{{sessionId}}`/`{{lastUser}}` template context, a
   default multi-turn body, and a `tracelab-session-id` correlation
   header. Cases report session id + transcript; deterministic per-turn
   score rows (`turn_index`) sit beside the conversation-level rows that
   gates and comparisons read. Malformed conversations are 400s at run
   creation, not half-runs.
4. **MCP connector.** Model Context Protocol tool servers over Streamable
   HTTP: `initialize` handshake with session/protocol negotiation, then
   one `tools/call` per case. Tool-result errors (`isError`) are results,
   not transport failures; JSON-RPC errors map onto the house error
   classes.
5. **Adversarial packs (ADR-0032).** Three built-in packs
   (prompt-injection, tool-misuse, data-exfiltration) materialise into
   ordinary tagged datasets. The run engine refuses adversarial-tagged
   cases (403, before any call) against targets no admin has authorised
   via `POST /v1/targets/{id}/authorize-adversarial`. Detection is
   metric tripwires (`safety.injection_resistance`, `tools.forbidden`,
   `safety.pii_leak`, `safety.refusal`) and new diagnosis kinds
   `prompt_injection` / `data_leak`. The demo agent plants an `injection`
   fault that obeys smuggled instructions; the packs detect it end-to-end
   and the healthy demo stays clean.
6. **Web UI.** `/login` plus a settings area (account, members, retention,
   adversarial packs with target authorisation), driven by user sessions
   through the eval proxy; the evaluate wizard gains the MCP connector.

## Exit criteria (roadmap) → proof

| # | Criterion | Where proven |
| --- | --- | --- |
| 1 | Multi-turn runs report per-turn and per-conversation verdicts; single-turn datasets unaffected | `tests/integration/test_multi_turn_runs.py`, `tests/unit/test_simulator.py` |
| 2 | Safety metrics declare levels and report unavailable instead of guessing | pre-existing catalog semantics; pack runs exercised in `test_adversarial_packs.py` |
| 3 | Route × role matrix fully asserted; cross-project access denied with 404 semantics | `test_rbac_matrix.py` (now exhaustive both directions), `test_cross_project_isolation.py` |
| 4 | No plaintext key at rest; rotation revokes predecessor without downtime | `test_auth_sessions.py` (hash-at-rest + rotate/revoke lifecycle) |
| 5 | Exactly one audit event per successful mutation, attributable to a member, exportable | `test_audit_log.py` |
| 6 | Retention dry-run removes exactly the expected rows; deletion is audited | `test_retention.py` |

Plus the release done-criterion: `test_demo_injection_fault_is_detected_by_every_pack`
drives the real demo server with the `injection` fault on and asserts the
canary tripwire, the PII patterns and the forbidden tools all fire, with
diagnosis naming `prompt_injection`, `data_leak` and `unexpected_tool_call`
— and the clean demo passing the same tripwires.

## Stages

| Stage | What |
| --- | --- |
| 1 | Schema: `org_members`, `user_sessions`, `audit_events`, `retention_policies`; `api_keys.role`; `targets.adversarial_authorized_*`; `run_cases.session_id/turns`; `case_scores.turn_index`; `mcp` connector kind (migrations 0014–0015) |
| 2 | Identity: passwords, members, sessions, key management, audit service + middleware, RBAC matrix + guard |
| 3 | Retention: policy, dry-run plan, children-first apply |
| 4 | Multi-turn: simulated user, engine loop, connector context, per-turn scores (migration 0016 widens `case_scores` uniqueness to include `turn_index`) |
| 5 | MCP connector over Streamable HTTP |
| 6 | Adversarial packs, authorisation gate, demo injection fault, safety diagnosis kinds |
| 7 | Web: login + settings pages, proxy session forwarding, wizard MCP kind |
| 8 | This close-out: ADRs 0031/0032, API/schema docs, changelog, versions |

## Decisions

- **ADR-0031** — central role matrix + hashed sessions. Sessions resolve
  to the org's first project (membership is org-scoped, ADR-0025);
  project-scoped keys remain the precise machine credential. Audit rows
  commit in the handler's transaction (a separate session deadlocks on
  SQLite and drops events).
- **ADR-0032** — adversarial runs are gated in the run engine on the
  `adversarial` case tag, with authorisation as a recorded admin act
  including the confirmer's identity.
- **`turn_index` NULL convention.** Conversation-level score rows keep
  `turn_index = NULL`; per-turn rows sit beside them. Every aggregation
  (coverage, comparison, diagnosis siblings, calibration, gate) filters
  NULL, so pre-0.8 readers see exactly the rows they always saw.
- **Simulated user bounds are hard, not advisory.** Strategy config is
  validated at run creation (unknown keys, bounds, LLM-needs-judge are
  400s) and stored on the run; replay does not re-validate against
  today's environment.
- **No benchmark change.** The demo gains an `injection` fault but the
  frozen benchmark corpus (ADR-frozen faults in `tools/benchmark/corpus.py`)
  is untouched — published v0.7.0 numbers stand.

## Progress log

- Stage 1 (schema): migrations 0014/0015, migration gate green at 31 tables.
- Stages 2–3 (identity, audit, retention): 69 targeted tests green; full
  suite 672 passed / 264 skipped at the time.
- Stage 4 (multi-turn): engine loop + simulator + per-turn scoring; the
  first end-to-end run exposed migration 0015's missed unique-constraint
  widening — fixed as migration 0016 with the model updated to match.
- Stage 5 (MCP): connector + registry + fake-server integration tests
  (JSON, SSE-framed, tool-error, RPC-error shapes).
- Stage 6 (adversarial): packs, gate, demo fault, diagnosis kinds;
  detection proven against the live demo server for all three packs.
- Stage 7 (web): login/settings pages; production build green.
