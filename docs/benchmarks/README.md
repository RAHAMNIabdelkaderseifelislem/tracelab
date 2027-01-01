# Benchmark freeze flow

The fault-injection benchmark is only meaningful if the corpus it is
measured against cannot change underneath the published numbers. The
freeze is structural, not procedural (#39):

- `corpus-manifest.json` pins the sha256 of every corpus file
  (`tools/benchmark/corpus.py` expectations and
  `examples/demo-agent/golden.jsonl` items).
- CI runs `python tools/benchmark/run_benchmark.py --verify-only` on
  every push: a drifted corpus, or results generated against a different
  corpus than the manifest pins, fails the build.
- The benchmark itself refuses to write results while the corpus drifts
  from the manifest, and embeds the corpus hashes it ran against in the
  results `meta.corpus_sha256`.

To revise the corpus deliberately:

1. Edit the corpus and run
   `python tools/benchmark/run_benchmark.py --refreeze-corpus`.
2. Commit the corpus change **and** the manifest update — on their own,
   with no results changes in the same commit.
3. In a follow-up commit, rerun the benchmark and commit the fresh
   results. Reviewers can then see exactly what changed about the
   measuring stick before seeing new numbers.
