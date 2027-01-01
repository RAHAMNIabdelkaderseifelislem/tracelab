import { type LlmJudgeOptions, llmJudge } from './llm-judge.js';
import type { EvalContext, EvalOutcome, Evaluator } from './types.js';

/** Fraction of distinct retrieved IDs that are relevant. Empty retrieval scores 0. */
export function contextPrecision(
  retrieved: readonly string[],
  relevant: readonly string[],
): number {
  const found = new Set(retrieved);
  if (found.size === 0) return 0;
  const expected = new Set(relevant);
  return [...found].filter((id) => expected.has(id)).length / found.size;
}

/** Fraction of distinct relevant IDs retrieved. Empty relevance sets score 0. */
export function contextRecall(retrieved: readonly string[], relevant: readonly string[]): number {
  const expected = new Set(relevant);
  if (expected.size === 0) return 0;
  const found = new Set(retrieved);
  return [...expected].filter((id) => found.has(id)).length / expected.size;
}

export type GroundednessOptions = Omit<LlmJudgeOptions, 'rubric'>;

const GROUNDEDNESS_RUBRIC =
  'Assess whether each factual claim in the output is supported by the retrieved context and ' +
  'has an appropriate citation to it. Penalize unsupported claims, misleading or missing citations, ' +
  'and contradictions. Do not use outside knowledge as evidence.';

/**
 * Judge whether output claims are supported by the retrieved context and cite
 * their sources. The judge's score is normalized to 0..1, higher is better.
 * Requires `metadata.retrievedContexts` to be a nonempty array of strings.
 */
export function groundedness(options: GroundednessOptions): Evaluator {
  const judge = llmJudge({ ...options, rubric: GROUNDEDNESS_RUBRIC, includeInput: true });
  return {
    ...judge,
    id: 'ev_groundedness',
    name: 'groundedness',
    description: 'Model-graded support and citations against retrieved context.',
    async evaluate(context: EvalContext): Promise<EvalOutcome> {
      const docs = context.metadata?.retrievedContexts;
      if (
        !Array.isArray(docs) ||
        docs.length === 0 ||
        !docs.every((doc) => typeof doc === 'string' && doc.trim())
      ) {
        return { score: 0, passed: false, reason: 'no valid retrieved context provided' };
      }
      const contextualJudge = llmJudge({
        ...options,
        rubric: GROUNDEDNESS_RUBRIC,
        includeInput: true,
        judge: (request) => options.judge({ ...request, context }),
      });
      return contextualJudge.evaluate({
        ...context,
        input: { question: context.input, retrievedContexts: docs },
      });
    },
  };
}
