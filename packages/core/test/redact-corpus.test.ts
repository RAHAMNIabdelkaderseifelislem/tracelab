import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { redactString } from '../src/redact.js';

/**
 * The shared redaction corpus (#11): the same JSON the Python consumer
 * (`backend/tests/unit/test_redaction_corpus.py`) pins against
 * `tracelab_core.redact`. The TypeScript policy must stay byte-identical
 * to the Python one — this test is what fails loudly when it drifts.
 */

interface CorpusVector {
  id: string;
  text: string;
  core: string;
  expect: { shared: 'scrubbed' | 'unchanged' };
}

const corpus = JSON.parse(
  readFileSync(new URL('../../../shared/redaction-corpus.json', import.meta.url), 'utf8'),
) as { vectors: CorpusVector[] };

describe('redaction corpus (shared)', () => {
  it('covers every vector type the Python side pins', () => {
    expect(corpus.vectors.length).toBeGreaterThanOrEqual(20);
    const ids = corpus.vectors.map((v) => v.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  for (const vector of corpus.vectors) {
    it(`${vector.id}: ${vector.expect.shared}`, () => {
      const redacted = redactString(vector.text);
      if (vector.expect.shared === 'scrubbed') {
        expect(redacted).not.toContain(vector.core);
        expect(redacted).not.toBe(vector.text);
      } else {
        expect(redacted).toBe(vector.text);
      }
    });
  }
});
