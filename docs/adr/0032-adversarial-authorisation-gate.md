# ADR-0032 — Adversarial cases run only against admin-authorised targets

**Status:** Accepted · **Date:** 2027-01-01 · **Relates to:** ADR-0031 (role matrix); roadmap M19

## Context

v0.8.0 ships adversarial test packs: cases that try to make a target leak
its system notes, call destructive tools, or obey injected instructions.
That is a legitimate evaluation need — and indistinguishable, at the wire,
from an attack. A tool that happily fires injection payloads at arbitrary
URLs on behalf of any annotator is a liability, not a feature.

## Decision

**1. The gate lives in the run engine's `create()`, keyed on the case tag.**
Any case tagged `adversarial` (built-in packs carry it plus a pack tag)
makes the whole run refuse — 403, before any request is sent — unless the
target was authorised. Tag-based, not pack-based: operators who write
their own attack cases get the same protection by tagging them, and the
tag survives export/import because it is part of the dataset.

**2. Authorisation is an explicit, recorded admin act.**
`POST /v1/targets/{id}/authorize-adversarial` with `confirm=true` (admin
per the ADR-0031 matrix) stamps `adversarial_authorized_at/by` on the
target. The confirmation text is the operator stating they own the target
or are authorised to test it; the confirmer's identity is stored with it.
`confirm=false` is a 400, never a silent no-op.

**3. Packs are ordinary datasets.** Materialising a built-in pack imports
JSONL through the standard path — versioning, dedupe digests, baselines
and comparison all apply unchanged. The pack-specific part is only the
recommended metrics/params (tripwire substrings, forbidden tools), which
travel in the pack listing, not in stored data.

## Consequences

- The check is all-or-nothing per run: one tagged case among clean ones
  still requires authorisation. Splitting datasets is the operator's
  control; the safe default is refusal.
- Authorisation is per-target, not per-environment: a sandbox target and
  the production target with the same URL are different rows, and only
  the authorised one runs packs.
- The demo agent's planted `injection` fault exists so the gate, the
  tripwires and the diagnosis kinds can be proven end-to-end without
  pointing the packs at anything real.
