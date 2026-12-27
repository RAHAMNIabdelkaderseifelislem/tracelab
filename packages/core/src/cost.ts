/**
 * Cost accounting.
 *
 * Prices move constantly. The table below is a *default* used only when the
 * caller does not pass a price. Override it in one place:
 *
 * ```ts
 * import { setModelPricing } from '@tracelab/core';
 * setModelPricing('my-finetune', { input: 0.6, output: 2.4 });
 * ```
 *
 * Units are US dollars per 1,000,000 tokens.
 */
import type { TokenUsage } from './types.js';

export interface ModelPricing {
  /** USD per 1M input tokens. */
  input: number;
  /** USD per 1M output tokens. */
  output: number;
  /** USD per 1M cached-read tokens, when the provider bills them separately. */
  cacheRead?: number;
  /** USD per 1M cached-write tokens. */
  cacheWrite?: number;
}

/**
 * Default price book. Because providers change pricing without notice, treat
 * these as best-effort defaults and always pass your contracted prices for
 * billing-grade reporting.
 */
const DEFAULT_PRICING: Record<string, ModelPricing> = {
  'gpt-4o': { input: 2.5, output: 10 },
  'gpt-4o-mini': { input: 0.15, output: 0.6 },
  'gpt-4.1': { input: 2, output: 8 },
  'gpt-4.1-mini': { input: 0.4, output: 1.6 },
  'gpt-4.1-nano': { input: 0.1, output: 0.4 },
  'o3-mini': { input: 1.1, output: 4.4 },
  'text-embedding-3-small': { input: 0.02, output: 0 },
  'text-embedding-3-large': { input: 0.13, output: 0 },
  'claude-3-5-sonnet': { input: 3, output: 15 },
  'claude-3-5-haiku': { input: 0.8, output: 4 },
  'claude-sonnet-4': { input: 3, output: 15 },
  'claude-opus-4': { input: 15, output: 75 },
  'gemini-1.5-pro': { input: 1.25, output: 5 },
  'gemini-1.5-flash': { input: 0.075, output: 0.3 },
  'gemini-2.0-flash': { input: 0.1, output: 0.4 },
  'mistral-large': { input: 2, output: 6 },
  'llama-3.1-70b': { input: 0.59, output: 0.79 },
  'llama-3.1-8b': { input: 0.05, output: 0.08 },
};

const pricing = new Map<string, ModelPricing>(Object.entries(DEFAULT_PRICING));

/**
 * Normalise a model string so aliases resolve: strips vendor prefixes
 * (`openai/`, `anthropic.`), dated suffixes (`-2024-08-06`) and lowercases.
 */
export function normalizeModelName(model: string): string {
  let name = model.trim().toLowerCase();
  const slash = name.lastIndexOf('/');
  if (slash !== -1) name = name.slice(slash + 1);
  const dot = name.match(/^[a-z]+\.(.+)$/);
  if (dot?.[1]) name = dot[1];
  name = name.replace(/@.*$/, '');
  name = name.replace(/-(latest|\d{4}-\d{2}-\d{2}|\d{8})$/, '');
  name = name.replace(/-\d{4}-\d{2}-\d{2}$/, '');
  return name;
}

/** Register or override pricing for a model. */
export function setModelPricing(model: string, price: ModelPricing): void {
  pricing.set(normalizeModelName(model), price);
}

/** Remove a model from the price book. */
export function clearModelPricing(model: string): void {
  pricing.delete(normalizeModelName(model));
}

/** Look up pricing, trying the normalised name and then a prefix match. */
export function getModelPricing(model?: string | null): ModelPricing | undefined {
  if (!model) return undefined;
  const name = normalizeModelName(model);
  const exact = pricing.get(name);
  if (exact) return exact;
  // Longest-prefix match so `gpt-4o-mini-2024-07-18` hits `gpt-4o-mini`
  // rather than `gpt-4o`.
  let best: { key: string; price: ModelPricing } | undefined;
  for (const [key, price] of pricing) {
    if (name.startsWith(key) && (!best || key.length > best.key.length)) {
      best = { key, price };
    }
  }
  return best?.price;
}

/** Fill `total` when the caller only reported input/output counts. */
export function normalizeUsage(usage?: TokenUsage | null): TokenUsage | undefined {
  if (!usage) return undefined;
  const input = usage.input ?? 0;
  const output = usage.output ?? 0;
  const total = usage.total ?? input + output;
  return {
    input: usage.input,
    output: usage.output,
    ...(usage.cacheRead !== undefined ? { cacheRead: usage.cacheRead } : {}),
    ...(usage.cacheWrite !== undefined ? { cacheWrite: usage.cacheWrite } : {}),
    total,
  };
}

/**
 * Compute cost in USD for one generation.
 * Returns `null` when the model is unknown, so the UI can distinguish
 * "free" from "we don't know" instead of silently reporting $0.
 */
export function computeCostUsd(
  model: string | null | undefined,
  usage?: TokenUsage | null,
): number | null {
  const price = getModelPricing(model);
  const u = normalizeUsage(usage);
  if (!price || !u) return null;

  const perMillion = (tokens: number | undefined, rate: number | undefined): number =>
    tokens && rate ? (tokens / 1_000_000) * rate : 0;

  const cost =
    perMillion(u.input, price.input) +
    perMillion(u.output, price.output) +
    perMillion(u.cacheRead, price.cacheRead) +
    perMillion(u.cacheWrite, price.cacheWrite);

  return Math.round(cost * 1e8) / 1e8;
}

/** Sum known costs, ignoring unknown (null) entries. */
export function sumCost(items: Array<{ costUsd?: number | null }>): number {
  let total = 0;
  for (const item of items) {
    if (typeof item.costUsd === 'number' && Number.isFinite(item.costUsd)) total += item.costUsd;
  }
  return Math.round(total * 1e8) / 1e8;
}
