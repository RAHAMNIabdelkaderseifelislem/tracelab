import { describe, expect, it } from 'vitest';
import {
  CATEGORIES,
  DEFAULT_FILTERS,
  agreementSummary,
  filterQueue,
} from '../lib/annotation-queue.js';
import type { HumanLabel } from '../lib/eval-types.js';
import type { RunCaseItem } from '../lib/types.js';

function item(id: string, extra: Partial<RunCaseItem> & { score?: number } = {}): RunCaseItem {
  const { score = 0.9, ...rest } = extra;
  return {
    id,
    lineNo: 1,
    status: 'succeeded',
    level: 'L2',
    replyLevel: 'L2',
    traceId: null,
    spanCount: 1,
    input: {},
    latencyMs: 10,
    costUsd: 0,
    scores: [{ metric: 'judge.correctness', value: score, passed: score >= 0.5, threshold: null }],
    ...rest,
  } as RunCaseItem;
}

function label(runCaseId: string, value: number, labeler = 'ada'): HumanLabel {
  return {
    id: `hl-${runCaseId}`,
    runId: 'run-1',
    runCaseId,
    metric: 'judge.correctness',
    label: value,
    labeler,
    note: null,
    createdAt: null,
    updatedAt: null,
  };
}

describe('filterQueue', () => {
  const cases = [
    item('c1', { tags: ['geography'], score: 0.2 }),
    item('c2', { tags: ['math'], score: 0.9 }),
    item('c3', { tags: ['geography', 'hard'], score: 0.8 }),
  ];

  it('filters by tag substring', () => {
    const queue = filterQueue(cases, [], { ...DEFAULT_FILTERS, tag: 'geo', onlyUnlabelled: false });
    expect(queue.map((c) => c.id)).toEqual(['c1', 'c3']);
  });

  it('filters by stored-score threshold in both directions', () => {
    const low = filterQueue(cases, [], {
      ...DEFAULT_FILTERS,
      metric: 'judge.correctness',
      operator: 'le',
      threshold: 0.5,
      onlyUnlabelled: false,
    });
    expect(low.map((c) => c.id)).toEqual(['c1']);
    const high = filterQueue(cases, [], {
      ...DEFAULT_FILTERS,
      metric: 'judge.correctness',
      operator: 'ge',
      threshold: 0.85,
      onlyUnlabelled: false,
    });
    expect(high.map((c) => c.id)).toEqual(['c2']);
  });

  it('drops cases already labelled under the selected metric', () => {
    const queue = filterQueue(cases, [label('c1', 0)], {
      ...DEFAULT_FILTERS,
      metric: 'judge.correctness',
    });
    expect(queue.map((c) => c.id)).not.toContain('c1');
  });
});

describe('agreementSummary', () => {
  it('pairs labels with stored scores and attributes reviewers', () => {
    const cases = [item('c1', { score: 1 }), item('c2', { score: 0 })];
    const summary = agreementSummary(cases, [
      label('c1', 1, 'ada'),
      label('c2', 0.5, 'ada'),
      label('c2', 0.5, 'ben'),
    ]);
    expect(summary.labelled).toBe(3);
    expect(summary.paired).toBe(3);
    expect(summary.mae).toBeCloseTo(1 / 3);
    expect(summary.perReviewer).toEqual([
      { labeler: 'ada', labels: 2 },
      { labeler: 'ben', labels: 1 },
    ]);
    expect(summary.perMetric[0]?.mae).toBeCloseTo(1 / 3);
  });

  it('is honest when nothing pairs', () => {
    const summary = agreementSummary([], [label('ghost', 0.5)]);
    expect(summary.paired).toBe(0);
    expect(summary.mae).toBeNull();
  });
});

describe('CATEGORIES', () => {
  it('maps onto the 0..1 label scale', () => {
    expect(CATEGORIES.map((c) => c.value)).toEqual([1, 0.5, 0]);
  });
});
