# ADR-0020: Tailwind CSS plus shadcn/ui with vendored primitives

**Status:** Accepted - **Date:** 2026-12-27

## Context

The dashboard needs consistent, accessible components fast, without adopting a
heavy design system that dictates product structure. The mandated stack includes
Tailwind and shadcn/ui. The current dashboard (v0.1.0) uses hand-written CSS with
no component library.

## Decision

Tailwind CSS for styling with design tokens as CSS variables in `styles/tailwind.css`,
consumed by `tailwind.config.ts`. shadcn/ui primitives are **vendored source** in
`components/ui/` (not a runtime dependency), Radix-based, themed by the tokens.
Product components compose primitives and never restyle them inline. Status colours
(ok / error / unset / inconclusive) are tokens so that "unknown" looks identical
everywhere.

## Consequences

**Positive**
- Owning the component source means behaviour and appearance can be changed without
  fighting a library or waiting for an upstream release.
- Radix primitives give keyboard navigation and ARIA semantics for free, which is
  most of the WCAG 2.2 AA work.
- A strict token layer makes the "unknown vs zero" distinction (PP-10) a design
  system concern instead of a reviewer's memory.

**Negative**
- Vendored components are code we maintain; upstream fixes must be pulled manually.
- Tailwind utility classes in JSX can become unreadable without discipline
  (mitigated by extracting components rather than by abstractions like `@apply`).
- Regenerating components after a shadcn update can conflict with local edits.

## Alternatives considered

| Alternative | Why rejected |
| --- | --- |
| A full design system (MUI, Chakra) | Heavy, opinionated, and hard to make look like an observability tool |
| Plain CSS modules (status quo) | Slower to build accessible components; no token discipline |
| Headless UI plus bespoke CSS | Viable, but reinvents what shadcn/ui already bundles coherently |

## Revisit trigger

If vendored component drift becomes a maintenance burden across major versions,
switch to pinning shadcn/ui's registry output as a generated artifact in CI.
