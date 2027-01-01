/**
 * Human annotation queue logic (#9): pure filtering and agreement math,
 * kept out of the component so the behaviour is unit-testable.
 *
 * The queue is run cases, because that is what the labels endpoint
 * annotates (`PUT /v1/runs/{run}/cases/{case}/labels/{metric}` writes a
 * `source: 'human'` score). Filters narrow the run's cases by dataset
 * tag and by a stored score threshold; the agreement summary pairs
 * human labels against the stored scores they judge.
 */
import type { HumanLabel } from './eval-types';
import type { RunCaseItem } from './types';

export type ThresholdOperator = 'le' | 'ge' | 'any';

export interface QueueFilters {
  /** Substring match against the case's dataset tags ('' = any). */
  tag: string;
  /** Metric whose stored score the threshold applies to ('' = any case). */
  metric: string;
  operator: ThresholdOperator;
  threshold: number;
  /** Hide cases already labelled under the selected metric. */
  onlyUnlabelled: boolean;
}

export const DEFAULT_FILTERS: QueueFilters = {
  tag: '',
  metric: '',
  operator: 'le',
  threshold: 0.5,
  onlyUnlabelled: true,
};

/** Categorical answers map onto the backend's 0..1 label scale. */
export const CATEGORIES: Array<{ name: string; value: number }> = [
  { name: 'correct', value: 1 },
  { name: 'partial', value: 0.5 },
  { name: 'wrong', value: 0 },
];

/** First recorded score for a metric on a case (conversation-level rows sort first on the wire). */
export function caseScore(caseItem: RunCaseItem, metric: string): number | null {
  const score = caseItem.scores.find((s) => s.metric === metric && s.value !== null);
  return score ? score.value : null;
}

export function isLabelled(labels: HumanLabel[], caseId: string, metric: string): boolean {
  return labels.some((l) => l.runCaseId === caseId && (metric === '' || l.metric === metric));
}

export function filterQueue(
  cases: RunCaseItem[],
  labels: HumanLabel[],
  filters: QueueFilters,
): RunCaseItem[] {
  const tag = filters.tag.trim().toLowerCase();
  return cases.filter((caseItem) => {
    if (tag && !(caseItem.tags ?? []).some((t) => t.toLowerCase().includes(tag))) return false;
    if (filters.onlyUnlabelled && isLabelled(labels, caseItem.id, filters.metric)) return false;
    if (filters.metric && filters.operator !== 'any') {
      const value = caseScore(caseItem, filters.metric);
      if (value === null) return false;
      if (filters.operator === 'le' && value > filters.threshold) return false;
      if (filters.operator === 'ge' && value < filters.threshold) return false;
    }
    return true;
  });
}

export interface MetricAgreement {
  metric: string;
  labelled: number;
  paired: number;
  /** Mean |label − stored score| over paired rows; null when nothing pairs. */
  mae: number | null;
}

export interface ReviewerCount {
  labeler: string;
  labels: number;
}

export interface AgreementSummary {
  labelled: number;
  paired: number;
  mae: number | null;
  perMetric: MetricAgreement[];
  perReviewer: ReviewerCount[];
}

/** Pair every human label with the stored score it judges and summarise. */
export function agreementSummary(cases: RunCaseItem[], labels: HumanLabel[]): AgreementSummary {
  const casesById = new Map(cases.map((c) => [c.id, c]));
  const perMetric = new Map<string, MetricAgreement & { errorSum: number }>();
  const perReviewer = new Map<string, number>();
  let paired = 0;
  let errorSum = 0;

  for (const label of labels) {
    const key = label.labeler?.trim() || 'unknown';
    perReviewer.set(key, (perReviewer.get(key) ?? 0) + 1);

    const entry = perMetric.get(label.metric) ?? {
      metric: label.metric,
      labelled: 0,
      paired: 0,
      mae: null,
      errorSum: 0,
    };
    entry.labelled += 1;

    const caseItem = casesById.get(label.runCaseId);
    const stored = caseItem ? caseScore(caseItem, label.metric) : null;
    if (stored !== null) {
      const error = Math.abs(label.label - stored);
      entry.paired += 1;
      entry.errorSum += error;
      paired += 1;
      errorSum += error;
    }
    perMetric.set(label.metric, entry);
  }

  const metrics = [...perMetric.values()].map(({ errorSum: sum, ...entry }) => ({
    ...entry,
    mae: entry.paired > 0 ? sum / entry.paired : null,
  }));

  return {
    labelled: labels.length,
    paired,
    mae: paired > 0 ? errorSum / paired : null,
    perMetric: metrics.sort((a, b) => a.metric.localeCompare(b.metric)),
    perReviewer: [...perReviewer.entries()]
      .map(([labeler, count]) => ({ labeler, labels: count }))
      .sort((a, b) => b.labels - a.labels),
  };
}

/** Every metric name present on the run's cases, sorted. */
export function caseMetrics(cases: RunCaseItem[]): string[] {
  const names = new Set<string>();
  for (const caseItem of cases) {
    for (const score of caseItem.scores) names.add(score.metric);
  }
  return [...names].sort();
}
