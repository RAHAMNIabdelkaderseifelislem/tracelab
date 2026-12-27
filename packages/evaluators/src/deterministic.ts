/**
 * Deterministic evaluators.
 *
 * These are cheap, reproducible and run on every commit. They are the
 * backbone of a CI gate: an LLM judge can be flaky, `exact-match` cannot.
 */
import { Ajv, type ErrorObject } from 'ajv';
import {
  type EvalContext,
  type EvalOutcome,
  type Evaluator,
  asText,
  toUnitScore,
} from './types.js';

const DEFAULT_PASS_THRESHOLD = 0.5;

interface ThresholdOptions {
  /** Score at or above which the case passes. Default 0.5. */
  passThreshold?: number;
}

/** Normalise for comparison: trim, collapse whitespace, lowercase. */
export function normalizeText(value: string): string {
  return value.trim().replace(/\s+/g, ' ').toLowerCase();
}

export interface ExactMatchOptions extends ThresholdOptions {
  caseSensitive?: boolean;
  /** Strip punctuation before comparing. Default false. */
  ignorePunctuation?: boolean;
}

/** Binary check that output equals the reference output. */
export function exactMatch(options: ExactMatchOptions = {}): Evaluator {
  const caseSensitive = options.caseSensitive ?? false;
  return {
    id: 'ev_exact_match',
    name: 'exact-match',
    kind: 'deterministic',
    description: 'Output equals the expected value (whitespace-normalised).',
    evaluate({ output, expected }: EvalContext): EvalOutcome {
      if (expected === undefined) {
        return { score: 0, passed: false, reason: 'no expected value in dataset row' };
      }
      const prep = (text: string): string => {
        let out = text.trim().replace(/\s+/g, ' ');
        if (options.ignorePunctuation) out = out.replace(/[.,!?;:'"()[\]{}]/g, '');
        return caseSensitive ? out : out.toLowerCase();
      };
      const a = prep(asText(output));
      const b = prep(asText(expected));
      const passed = a === b;
      return {
        score: passed ? 1 : 0,
        passed,
        reason: passed ? 'identical' : `expected ${JSON.stringify(b)}, got ${JSON.stringify(a)}`,
      };
    },
  };
}

export interface ContainsOptions extends ThresholdOptions {
  /** Require every needle, not just one. Default true. */
  requireAll?: boolean;
  caseSensitive?: boolean;
}

/**
 * Check that the output contains the expected substring(s). `expected` may be
 * a string or an array of strings.
 */
export function contains(options: ContainsOptions = {}): Evaluator {
  const requireAll = options.requireAll ?? true;
  const caseSensitive = options.caseSensitive ?? false;
  return {
    id: 'ev_contains',
    name: 'contains',
    kind: 'deterministic',
    description: 'Output contains the expected substring(s).',
    evaluate({ output, expected }: EvalContext): EvalOutcome {
      const needles = (Array.isArray(expected) ? expected : [expected])
        .filter((value): value is string => typeof value === 'string' && value.length > 0)
        .map((value) => (caseSensitive ? value : value.toLowerCase()));
      if (needles.length === 0) {
        return { score: 0, passed: false, reason: 'no string expected value in dataset row' };
      }
      const haystack = caseSensitive ? asText(output) : asText(output).toLowerCase();
      const hits = needles.filter((needle) => haystack.includes(needle));
      const score = hits.length / needles.length;
      const passed = requireAll ? hits.length === needles.length : hits.length > 0;
      const missing = needles.filter((needle) => !hits.includes(needle));
      return {
        score: toUnitScore(score),
        passed,
        reason:
          missing.length === 0
            ? `all ${needles.length} substring(s) present`
            : `missing ${missing.length}/${needles.length}: ${missing.map((m) => JSON.stringify(m)).join(', ')}`,
      };
    },
  };
}

export interface RegexOptions extends ThresholdOptions {
  /** Regex flags. Default `i`. */
  flags?: string;
}

/** Match the output against a regular expression. */
export function regexMatch(pattern: string | RegExp, options: RegexOptions = {}): Evaluator {
  const source = typeof pattern === 'string' ? pattern : pattern.source;
  const flags = typeof pattern === 'string' ? (options.flags ?? 'i') : pattern.flags;
  return {
    id: 'ev_regex_match',
    name: 'regex-match',
    kind: 'deterministic',
    description: `Output matches /${source}/${flags}.`,
    evaluate({ output }: EvalContext): EvalOutcome {
      const re = new RegExp(source, flags);
      const text = asText(output);
      const match = re.test(text);
      return {
        score: match ? 1 : 0,
        passed: match,
        reason: match ? `matched /${source}/${flags}` : `no match for /${source}/${flags}`,
      };
    },
  };
}

export interface JsonSchemaOptions extends ThresholdOptions {
  /** Fail when the value parses but violates the schema. */
  strict?: boolean;
}

/**
 * Structural validation with JSON Schema (draft 2020-12, via Ajv).
 * Parses the output first when it is a JSON string.
 */
export function jsonSchema(
  schema: Record<string, unknown>,
  options: JsonSchemaOptions = {},
): Evaluator {
  const ajv = new Ajv({ allErrors: true, strict: options.strict ?? false });
  const validate = ajv.compile(schema);
  return {
    id: 'ev_json_schema',
    name: 'json-schema',
    kind: 'deterministic',
    description: 'Output is valid JSON conforming to the given schema.',
    evaluate({ output }: EvalContext): EvalOutcome {
      // A plain string is a legitimate value for `{ "type": "string" }`, so a
      // failed JSON.parse is not by itself a failure: fall back to validating
      // the raw value and let the schema decide.
      let parsed: unknown = output;
      let parseFailed = false;
      if (typeof output === 'string') {
        try {
          parsed = JSON.parse(output);
        } catch {
          parsed = output;
          parseFailed = true;
        }
      }
      const valid = validate(parsed);
      if (valid) return { score: 1, passed: true, reason: 'schema valid' };
      const errors = (validate.errors ?? []).map(formatAjvError).slice(0, 5);
      const prefix = parseFailed ? 'output is not valid JSON; ' : '';
      return { score: 0, passed: false, reason: `${prefix}schema violation: ${errors.join('; ')}` };
    },
  };
}

function formatAjvError(error: ErrorObject): string {
  const path = error.instancePath || '/';
  return `${path} ${error.message ?? 'is invalid'}`;
}

/**
 * Extract the first number from free-form text. Deliberately stricter than
 * stripping non-digits: `score=0.93` must yield 0.93, not a parse error from
 * leftover exponent letters.
 */
export function firstNumber(text: string): number {
  const match = text.match(/-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/);
  return match ? Number.parseFloat(match[0]) : Number.NaN;
}

export interface NumericOptions extends ThresholdOptions {
  /** Numeric value must be `>= min`. */
  min?: number;
  /** Numeric value must be `<= max`. */
  max?: number;
  /**
   * Read the number from case metadata under this key instead of parsing the
   * output text. Useful for metrics like `faithfulness` or `costUsd`.
   */
  fromMetadata?: string;
}

/** Extract the first number from the output (or metadata) and bound it. */
export function numericRange(options: NumericOptions = {}): Evaluator {
  return {
    id: 'ev_numeric_range',
    name: 'numeric-range',
    kind: 'deterministic',
    description: 'A numeric value extracted from the output or metadata is inside a range.',
    evaluate({ output, metadata }: EvalContext): EvalOutcome {
      const raw = options.fromMetadata ? metadata?.[options.fromMetadata] : output;
      const value = typeof raw === 'number' ? raw : firstNumber(asText(raw));
      if (!Number.isFinite(value)) {
        return { score: 0, passed: false, reason: 'no numeric value found' };
      }
      const minOk = options.min === undefined || value >= options.min;
      const maxOk = options.max === undefined || value <= options.max;
      const passed = minOk && maxOk;
      const bounds = `[${options.min ?? '-inf'}, ${options.max ?? 'inf'}]`;
      return {
        score: passed ? 1 : 0,
        passed,
        reason: passed ? `${value} within ${bounds}` : `${value} outside ${bounds}`,
      };
    },
  };
}

/**
 * Latency budget. Score degrades linearly past the budget rather than snapping
 * to zero, so a run that is 10% slow looks better than one that is 400% slow.
 */
export function latencyBudget(maxMs: number, options: ThresholdOptions = {}): Evaluator {
  const passThreshold = options.passThreshold ?? DEFAULT_PASS_THRESHOLD;
  return {
    id: 'ev_latency_budget',
    name: 'latency-budget',
    kind: 'statistical',
    description: `Case latency should stay under ${maxMs} ms.`,
    evaluate({ latencyMs }: EvalContext): EvalOutcome {
      if (typeof latencyMs !== 'number') {
        return { score: 0, passed: false, reason: 'no latency recorded' };
      }
      const ratio = latencyMs <= maxMs ? 1 : Math.max(0, 1 - (latencyMs - maxMs) / maxMs);
      const score = toUnitScore(ratio);
      return {
        score,
        passed: score >= passThreshold,
        reason: `${Math.round(latencyMs)} ms vs budget ${maxMs} ms`,
      };
    },
  };
}

/** Cost budget, same linear-degradation model as `latencyBudget`. */
export function costBudget(maxUsd: number, options: ThresholdOptions = {}): Evaluator {
  const passThreshold = options.passThreshold ?? DEFAULT_PASS_THRESHOLD;
  return {
    id: 'ev_cost_budget',
    name: 'cost-budget',
    kind: 'statistical',
    description: `Case cost should stay under $${maxUsd}.`,
    evaluate({ costUsd }: EvalContext): EvalOutcome {
      if (typeof costUsd !== 'number') {
        return { score: 0, passed: false, reason: 'no cost recorded' };
      }
      if (maxUsd === 0) {
        const ok = costUsd === 0;
        return { score: ok ? 1 : 0, passed: ok, reason: `$${costUsd} vs budget $0` };
      }
      const ratio = costUsd <= maxUsd ? 1 : Math.max(0, 1 - (costUsd - maxUsd) / maxUsd);
      const score = toUnitScore(ratio);
      return {
        score,
        passed: score >= passThreshold,
        reason: `$${costUsd.toFixed(6)} vs budget $${maxUsd}`,
      };
    },
  };
}
