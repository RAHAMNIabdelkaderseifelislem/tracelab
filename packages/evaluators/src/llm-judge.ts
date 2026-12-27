/**
 * LLM-as-judge.
 *
 * TraceLab deliberately does **not** bundle a provider client. You pass a
 * `judge` function that turns a prompt into text; that keeps the package
 * dependency-free and lets you run judging through your own gateway, cache or
 * local model.
 *
 * ```ts
 * import OpenAI from 'openai';
 * const client = new OpenAI();
 * const judge = llmJudge({
 *   model: 'gpt-4o-mini',
 *   rubric: 'Is the answer factually supported by the context? 1 = no, 10 = fully.',
 *   judge: async ({ prompt }) => {
 *     const res = await client.chat.completions.create({
 *       model: 'gpt-4o-mini',
 *       messages: [{ role: 'user', content: prompt }],
 *     });
 *     return res.choices[0]?.message.content ?? '';
 *   },
 * });
 * ```
 */
import {
  type EvalContext,
  type EvalOutcome,
  type Evaluator,
  asText,
  toUnitScore,
} from './types.js';

export interface JudgeRequest {
  prompt: string;
  /** Model identifier the caller asked for. */
  model: string;
  /** Raw evaluation context, so callers can add caching or tracing. */
  context: EvalContext;
}

export type JudgeFn = (request: JudgeRequest) => Promise<string> | string;

export interface LlmJudgeOptions {
  /** Model identifier recorded on the evaluator. */
  model: string;
  /** Instructions describing what a good output looks like. */
  rubric: string;
  /** Transport that actually calls the model. */
  judge: JudgeFn;
  /** Maximum of the model's scale. Default 10. */
  scale?: number;
  /** Case mean score at or above which the case passes. Default 0.6. */
  passThreshold?: number;
  /** Include the dataset input in the prompt. Default true. */
  includeInput?: boolean;
  /** Include the reference answer in the prompt. Default true. */
  includeExpected?: boolean;
  /** Truncate each payload section to this many characters. Default 4000. */
  maxSectionChars?: number;
}

/** Parse a score out of a model reply, tolerating prose around it. */
export function parseJudgeReply(
  reply: string,
  scale: number,
): { score: number; reason: string } | null {
  const text = reply.trim();
  if (text.length === 0) return null;

  // 1. Preferred: a JSON object with a score field.
  const jsonMatch = text.match(/\{[\s\S]*\}/);
  if (jsonMatch) {
    try {
      const parsed = JSON.parse(jsonMatch[0]) as Record<string, unknown>;
      const rawScore = parsed.score ?? parsed.rating ?? parsed.value;
      const numeric =
        typeof rawScore === 'number'
          ? rawScore
          : typeof rawScore === 'string'
            ? Number.parseFloat(rawScore)
            : Number.NaN;
      if (Number.isFinite(numeric)) {
        return {
          score: clampToScale(numeric, scale),
          reason:
            typeof parsed.reason === 'string'
              ? parsed.reason
              : typeof parsed.explanation === 'string'
                ? parsed.explanation
                : '',
        };
      }
    } catch {
      /* fall through to the regex strategies */
    }
  }

  // 2. "score: 8", "rating = 7", "8/10", "8 out of 10"
  const labelled =
    text.match(/(?:score|rating|grade)\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)/i) ??
    text.match(/\b([0-9]+(?:\.[0-9]+)?)\s*(?:\/|out of)\s*([0-9]+(?:\.[0-9]+)?)/i);
  if (labelled) {
    const value = Number.parseFloat(labelled[1] as string);
    const denominator = labelled[2] ? Number.parseFloat(labelled[2]) : scale;
    if (Number.isFinite(value)) {
      const normalised =
        denominator > 0 && denominator !== scale ? (value / denominator) * scale : value;
      return { score: clampToScale(normalised, scale), reason: text.slice(0, 300) };
    }
  }

  // 3. Last resort: the first standalone number.
  const bare = text.match(/\b([0-9]+(?:\.[0-9]+)?)\b/);
  if (bare) {
    return {
      score: clampToScale(Number.parseFloat(bare[1] as string), scale),
      reason: text.slice(0, 300),
    };
  }

  return null;
}

function clampToScale(value: number, scale: number): number {
  if (!Number.isFinite(value)) return 0;
  const safeScale = scale <= 0 ? 1 : scale;
  return Math.min(safeScale, Math.max(0, value));
}

function section(label: string, value: unknown, maxChars: number): string {
  const text = asText(value);
  const clipped = text.length > maxChars ? `${text.slice(0, maxChars)}…` : text;
  return `## ${label}\n${clipped}\n`;
}

/** Build the judging prompt. Exported so callers can log or cache it. */
export function buildJudgePrompt(context: EvalContext, options: LlmJudgeOptions): string {
  const maxChars = options.maxSectionChars ?? 4_000;
  const scale = options.scale ?? 10;
  const parts: string[] = [
    'You are an impartial evaluator for an LLM application.',
    `Rubric: ${options.rubric}`,
    `Score the output from 0 to ${scale}, where 0 is a complete failure and ${scale} is perfect.`,
    '',
  ];
  if (options.includeInput !== false && context.input !== undefined) {
    parts.push(section('Input', context.input, maxChars));
  }
  if (options.includeExpected !== false && context.expected !== undefined) {
    parts.push(section('Reference answer', context.expected, maxChars));
  }
  parts.push(section('Output to evaluate', context.output, maxChars));
  parts.push(
    'Reply with JSON only, no markdown fence:',
    '{"score": <number>, "reason": "<one sentence>"}',
  );
  return parts.join('\n');
}

/** Create an evaluator that grades outputs with a model. */
export function llmJudge(options: LlmJudgeOptions): Evaluator {
  const scale = options.scale ?? 10;
  const passThreshold = options.passThreshold ?? 0.6;

  return {
    id: 'ev_llm_judge',
    name: 'llm-judge',
    kind: 'model-graded',
    description: `Model-graded on a 0..${scale} scale using ${options.model}.`,
    async evaluate(context: EvalContext): Promise<EvalOutcome> {
      const prompt = buildJudgePrompt(context, options);
      const reply = await options.judge({ prompt, model: options.model, context });
      const parsed = parseJudgeReply(reply, scale);
      if (!parsed) {
        return {
          score: 0,
          passed: false,
          reason: `judge reply contained no parseable score: ${reply.slice(0, 200)}`,
        };
      }
      const score = toUnitScore(parsed.score / scale);
      return {
        score,
        passed: score >= passThreshold,
        reason: parsed.reason || `judge score ${parsed.score}/${scale}`,
      };
    },
  };
}
