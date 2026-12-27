/**
 * Evaluator contracts.
 *
 * Every evaluator returns a score on the same `0..1` scale, higher is better.
 * That single invariant is what lets TraceLab aggregate unrelated metrics into
 * one pass rate and one regression gate.
 */

/** Everything an evaluator is allowed to look at. */
export interface EvalContext {
  /** Dataset row input. */
  input: unknown;
  /** Expected / reference output, when the dataset provides one. */
  expected?: unknown;
  /** What the system under test produced. */
  output: unknown;
  /**
   * Arbitrary per-case context. For groundedness, `retrievedContexts` is a
   * nonempty array of source text strings, including citation labels if used.
   * The precision and recall helpers take arrays of string IDs directly.
   */
  metadata?: Record<string, unknown>;
  /** Measured latency for the case, when available. */
  latencyMs?: number;
  /** Measured cost for the case in USD, when available. */
  costUsd?: number;
}

export interface EvalOutcome {
  /** `0..1`, higher is better. */
  score: number;
  /** Whether this outcome counts as a pass for the case. */
  passed: boolean;
  /** Short human-readable justification, surfaced in the dashboard. */
  reason?: string;
}

export interface Evaluator {
  /** Stable id, e.g. `ev_exact_match`. */
  readonly id: string;
  /** Display name, e.g. `exact-match`. */
  readonly name: string;
  readonly kind: 'deterministic' | 'model-graded' | 'statistical';
  readonly description?: string;
  evaluate(context: EvalContext): Promise<EvalOutcome> | EvalOutcome;
}

/** Clamp any number into the canonical `0..1` range. */
export function toUnitScore(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(1, Math.max(0, value));
}

/** Coerce an arbitrary output into searchable text. */
export function asText(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}
