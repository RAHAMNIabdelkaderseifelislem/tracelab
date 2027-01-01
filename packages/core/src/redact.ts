/**
 * Secret redaction.
 *
 * TraceLab ships prompt and completion payloads, which routinely contain API
 * keys, bearer tokens and personal data. Redaction runs **client-side** before
 * any export so secrets never leave the application process.
 *
 * The policy is conservative: when a key looks secret, the whole value is
 * replaced. Redacting a benign value is a minor annoyance; leaking a key is an
 * incident.
 */

const SECRET_KEY_PATTERNS: RegExp[] = [
  /(^|[_.-])(api[_-]?key|apikey)($|[_.-])/i,
  /(^|[_.-])(access[_-]?token|refresh[_-]?token|id[_-]?token)($|[_.-])/i,
  /(^|[_.-])(auth|authorization|bearer)($|[_.-])/i,
  /(^|[_.-])(secret|client[_-]?secret|private[_-]?key)($|[_.-])/i,
  /(^|[_.-])(password|passwd|pwd)($|[_.-])/i,
  /(^|[_.-])(cookie|set-cookie|session[_-]?id)($|[_.-])/i,
  /(^|[_.-])(credential|credentials)($|[_.-])/i,
  /(^|[_.-])signature($|[_.-])/i,
];

/**
 * Value-shaped patterns. These catch secrets that appear *inside* free-form
 * strings such as a tool result or an HTTP body.
 *
 * Convention: a pattern with **no** capture group has its whole match
 * replaced. A pattern with a leading capture group keeps group 1 as a
 * human-readable prefix (so `Bearer abc123` becomes `Bearer [REDACTED]`).
 */
const SECRET_VALUE_PATTERNS: RegExp[] = [
  /\bgh[pousr]_[A-Za-z0-9]{16,}\b/g,
  /\bgithub_pat_[A-Za-z0-9_]{10,}\b/g,
  /\bsk-[A-Za-z0-9_-]{16,}\b/g,
  /\bxox[baprs]-[A-Za-z0-9-]{10,}\b/g,
  /\bAKIA[0-9A-Z]{16}\b/g,
  /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/g,
  /(Bearer\s+)[A-Za-z0-9._~+/=-]{12,}/gi,
  /(Basic\s+)[A-Za-z0-9+/=]{12,}/gi,
  // Connection-string passwords: keep scheme/user readable, drop the
  // password between ":" and "@" (#11 corpus, mirrors redact.py). Explicit
  // scheme alternation + bounded password: optional-group nesting with an
  // unbounded tail was flagged as a ReDoS shape (CodeQL js/redos).
  /((?:postgresql|postgres|mongodb\+srv|mongodb|mysql|redis|amqp):\/\/[^/\s:@]+:)[^@\s]{1,64}(?=@)/gi,
];

/**
 * Payment-card numbers. A regex cannot check the Luhn digit, so this finds
 * *candidates* and the checksum decides. Only 15- and 16-digit candidates are
 * considered - the lengths of essentially every card in circulation - because
 * wider bands eat data: a 13-digit epoch in milliseconds, a 14-digit compact
 * timestamp and a 19-digit snowflake id each pass Luhn about one time in ten.
 * A PAN written with 13-14 or 17-19 digits is therefore missed, deliberately;
 * the corpus test in this package and the Python one record that boundary.
 *
 * Kept byte-identical to `shared/src/tracelab_core/redact.py`: the parity gate
 * compares redacted payloads, and two policies is one policy too many.
 */
const CARD_CANDIDATE = /\b(?:\d[ -]?){14,15}\d\b/g;

export function luhnValid(digits: string): boolean {
  let total = 0;
  const reversed = digits.split('').reverse();
  for (let index = 0; index < reversed.length; index += 1) {
    let value = Number(reversed[index]);
    if (index % 2 === 1) {
      value *= 2;
      if (value > 9) value -= 9;
    }
    total += value;
  }
  return total % 10 === 0;
}

export function redactCardNumbers(input: string, replacement: string = REDACTED): string {
  return input.replace(CARD_CANDIDATE, (match) => {
    const digits = match.replace(/\D/g, '');
    if (digits.length !== 15 && digits.length !== 16) return match;
    return luhnValid(digits) ? replacement : match;
  });
}

/**
 * Apply one pattern, preserving a capture group 1 when the pattern declares
 * one (prefix convention above).
 */
function applyPattern(input: string, pattern: RegExp, replacement: string): string {
  return input.replace(pattern, (...args: unknown[]) => {
    // replace() args are: match, ...groups, offset, string
    const groups = args.slice(1, -2);
    const first = groups[0];
    return typeof first === 'string' ? `${first}${replacement}` : replacement;
  });
}

export const REDACTED = '[REDACTED]';

export interface RedactionOptions {
  /** Extra key patterns (matched case-insensitively against the key). */
  keyPatterns?: RegExp[];
  /** Extra value patterns; the first capture group is preserved. */
  valuePatterns?: RegExp[];
  /** Maximum string length before truncation. Default 10_000. */
  maxStringLength?: number;
  /** Maximum recursion depth before a value is replaced. Default 8. */
  maxDepth?: number;
  /** Maximum array items to keep per array. Default 100. */
  maxArrayLength?: number;
  /** Replace secrets with this token instead of `[REDACTED]`. */
  replacement?: string;
}

const DEFAULT_MAX_STRING = 10_000;
const DEFAULT_MAX_DEPTH = 8;
const DEFAULT_MAX_ARRAY = 100;

/** True when an attribute key should be fully redacted. */
export function isSecretKey(key: string): boolean {
  const patterns = SECRET_KEY_PATTERNS;
  for (const p of patterns) {
    if (p.test(key)) return true;
  }
  return false;
}

/** Scrub secret-shaped substrings out of a plain string. */
export function redactString(value: string, options: RedactionOptions = {}): string {
  const replacement = options.replacement ?? REDACTED;
  let out = value;
  for (const pattern of SECRET_VALUE_PATTERNS) {
    out = applyPattern(out, pattern, replacement);
  }
  for (const pattern of options.valuePatterns ?? []) {
    out = applyPattern(out, pattern, replacement);
  }
  out = redactCardNumbers(out, replacement);
  const max = options.maxStringLength ?? DEFAULT_MAX_STRING;
  if (out.length > max) {
    out = `${out.slice(0, max)}…[truncated ${out.length - max} chars]`;
  }
  return out;
}

/**
 * Deeply redact an arbitrary JSON-ish value.
 *
 * - Objects: keys matching a secret pattern are replaced wholesale.
 * - Strings: secret-shaped substrings are scrubbed, long strings truncated.
 * - Cyclic references and very deep structures are replaced with a marker
 *   instead of throwing.
 */
export function redact<T>(value: T, options: RedactionOptions = {}): T {
  const replacement = options.replacement ?? REDACTED;
  const maxDepth = options.maxDepth ?? DEFAULT_MAX_DEPTH;
  const seen = new WeakSet<object>();

  const walk = (node: unknown, depth: number, keyHint?: string): unknown => {
    if (keyHint !== undefined && isSecretKey(keyHint)) return replacement;

    if (node === null || node === undefined) return node;

    const type = typeof node;
    if (type === 'string') return redactString(node as string, options);
    if (type === 'number' || type === 'boolean') return node;
    if (type === 'bigint') return String(node);
    if (type === 'function' || type === 'symbol') return `[${type}]`;

    if (depth >= maxDepth) return '[TRUNCATED:max-depth]';

    if (node instanceof Date) return node.toISOString();
    if (node instanceof Error) {
      return {
        type: node.name,
        message: redactString(node.message, options),
      };
    }
    if (node instanceof Map) {
      return walk(Object.fromEntries(node), depth + 1);
    }
    if (node instanceof Set) {
      return walk(Array.from(node), depth + 1);
    }

    if (Array.isArray(node)) {
      const max = options.maxArrayLength ?? DEFAULT_MAX_ARRAY;
      const head = node.slice(0, max).map((item) => walk(item, depth + 1));
      if (node.length > max) head.push(`[TRUNCATED:${node.length - max} items]`);
      return head;
    }

    if (type === 'object') {
      const obj = node as Record<string, unknown>;
      if (seen.has(obj)) return '[CIRCULAR]';
      seen.add(obj);
      const out: Record<string, unknown> = {};
      for (const [k, v] of Object.entries(obj)) {
        out[k] = walk(v, depth + 1, k);
      }
      return out;
    }

    return replacement;
  };

  return walk(value, 0) as T;
}
