import {
  assertNoRegression,
  contains,
  costBudget,
  exactMatch,
  formatRegressionReport,
  jsonSchema,
  llmJudge,
  runEval,
} from '../../packages/evaluators/dist/index.js';
/**
 * TraceLab end-to-end quickstart.
 *
 *   npm install && npm run build
 *   node examples/quickstart/index.mjs
 *
 * Simulates a support agent: traces it with the SDK, scores a few cases, runs
 * the regression gate, and prints the report. No API server or network needed —
 * an in-memory exporter stands in for the HTTP transport.
 */
import { MemoryExporter, TraceLabClient } from '../../packages/sdk/dist/index.js';

// ---------------------------------------------------------------------------
// 1. Observe — trace an application
// ---------------------------------------------------------------------------
const exporter = new MemoryExporter();
const tracelab = new TraceLabClient({
  projectId: 'demo',
  exporter,
  flushIntervalMs: 0,
  environment: 'development',
  release: 'quickstart',
});

function fakeModelCall(prompt) {
  // Stand-in for a real provider call.
  return {
    text: prompt.includes('refund')
      ? 'Your duplicate charge is refunded; expect it in 3-5 working days.'
      : 'I can help with that.',
    usage: { input: 820, output: 64 },
  };
}

async function answer(question) {
  return tracelab.trace('support-agent', async (trace) => {
    trace.setInput({ question });
    trace.tag('quickstart');

    const docs = await trace.span('retrieve-policy', () => ({ documents: 2 }));
    trace.setMetadata({ retrieved: docs.documents });

    const generation = trace.generation('draft-answer', {
      model: 'gpt-4o-mini',
      provider: 'openai',
      input: { question },
    });

    const completion = fakeModelCall(question);
    // Deliberate demo of redaction: this attribute is replaced before export.
    generation.end({
      output: completion.text,
      usage: completion.usage,
      attributes: { api_key: 'sk-not-a-real-key-but-would-be-redacted' },
    });

    trace.score('groundedness', docs.documents > 0 ? 1 : 0);
    trace.setOutput(completion.text);
    return completion.text;
  });
}

const first = await answer('I was charged twice, can I get a refund?');
await tracelab.shutdown();

const exported = exporter.traces[0];
console.log('\n=== 1. TRACE ===');
console.log(`trace       ${exported.name} (${exported.id})`);
console.log(`spans       ${exported.spans.map((s) => `${s.name}[${s.type}]`).join(' → ')}`);
console.log(
  `cost        $${exported.spans.reduce((acc, s) => acc + (s.costUsd ?? 0), 0).toFixed(6)}`,
);
const llmSpan = exported.spans.find((s) => s.type === 'llm');
console.log(`redacted    api_key attribute -> ${String(llmSpan?.attributes?.api_key ?? 'n/a')}`);
console.log(`answer      ${first}`);

// ---------------------------------------------------------------------------
// 2. Evaluate — score a dataset
// ---------------------------------------------------------------------------
const cases = [
  { id: 'refund', input: 'I was charged twice, can I get a refund?', expected: 'refund' },
  { id: 'greeting', input: 'hello', expected: 'help' },
  { id: 'grounded', input: 'refund policy?', expected: ['refund', 'working days'] },
];

const target = async ({ input }) => {
  const output = await answer(String(input));
  return { output, usageReported: true };
};

const evaluators = [
  contains({ requireAll: false }),
  jsonSchema({ type: 'string', minLength: 10 }),
  costBudget(0.01),
  llmJudge({
    model: 'stub-judge',
    rubric: 'Is the answer helpful and specific?',
    judge: ({ prompt }) =>
      // A real implementation would call a model here.
      JSON.stringify({ score: prompt.includes('refund') ? 9 : 6, reason: 'stub judgement' }),
  }),
];

const current = await runEval({ name: 'quickstart', cases, target, evaluators, concurrency: 3 });

console.log('\n=== 2. EVAL RUN ===');
console.log(
  `pass rate   ${(current.summary.passRate * 100).toFixed(0)}% (${current.summary.passed}/${current.summary.total})`,
);
console.log(`mean score  ${current.summary.avgScore.toFixed(3)}`);
console.log(`p95 latency ${current.summary.p95LatencyMs}ms`);
for (const result of current.results) {
  const detail = result.scores.map((s) => `${s.name}=${s.value.toFixed(2)}`).join(' ');
  console.log(`  ${result.passed ? 'PASS' : 'FAIL'} ${result.caseId.padEnd(9)} ${detail}`);
}

// ---------------------------------------------------------------------------
// 3. Improve — gate a change against a baseline
// ---------------------------------------------------------------------------
const baseline = {
  results: current.results.map((result) => ({ ...result, passed: true })),
};

console.log('\n=== 3. REGRESSION GATE ===');
try {
  const report = assertNoRegression(baseline, current, { maxPassRateDrop: 0.01 });
  console.log(formatRegressionReport(report));
} catch (error) {
  console.log(error.message);
  console.log(formatRegressionReport(error.report));
  console.log('\n(Expected: the stub judge scores the greeting case below the pass threshold.)');
}

await tracelab.shutdown();
