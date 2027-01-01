# Release policy: one version, honest tags

How a TraceLab release is numbered and tagged, so that a version string
anywhere — a package manifest, a PyPI-style build, an HTTP response, a
git tag — means the same commit everywhere.

## The version has one source of truth (#31)

The repo-root **`VERSION`** file holds the product version (e.g. `0.8.1`).
Every version-bearing artifact must equal it:

| Artifact | Where |
| --- | --- |
| npm root + workspaces | `package.json`, `apps/*/package.json`, `packages/*/package.json`, `package-lock.json` |
| Python distributions | `[project] version` in `backend/pyproject.toml`, `sdk/python/pyproject.toml`, `shared/pyproject.toml` |
| Runtime constants | `VERSION` in `backend/src/tracelab_server/__init__.py` and `shared/src/tracelab_core/__init__.py`; `__version__` in `sdk/python/src/tracelab/__init__.py`; `export const VERSION` in `packages/core/src/index.ts` |

`python3 tools/check_versions.py` verifies all of them against `VERSION`
and exits 1 listing any drift. CI runs it on every push, and the release
workflow runs it against the tag (`check_versions.py 0.8.1`) before
publishing — a tag cut from a drifted tree cannot ship.

To bump: edit `VERSION`, then set every artifact above to match (the
checker lists exactly what is out of sync). Internal `@tracelab/*`
dependency ranges are exact versions and bump with the rest.

Deliberately **not** the product version: `METRIC_VERSION` in the
evaluation catalogue versions the metric definitions, and moves on its
own schedule.

## Tags point at `main`, and stay put (#32)

- Release tags are **`vX.Y.Z` on the squash-merged commit on `main`** —
  the exact commit the release was built from. Never tag a feature
  branch, a pre-merge commit, or a commit that was later superseded by a
  squash (its tree may match, but its history does not exist on `main`).
- Tags are **annotated** (`git tag -a`), carrying the release summary, so
  `git show vX.Y.Z` explains itself.
- A published tag **never moves silently**. If one is ever found to point
  at the wrong commit, the fix is a documented erratum: move the tag,
  and record — in the release notes of the next minor and in this file —
  what it pointed at before, what it points at now, and why. Consumers
  who pinned the old object keep working: git resolves the tag name to
  the new commit on next fetch, and the erratum is the audit trail.

### Errata

- **v0.5.0** (2027-01, recorded with v0.8.1): the tag originally pointed
  at `8f9cdb8`, a pre-squash commit that never landed on `main` (the
  release itself shipped from `1d68e72` on `main`). Moved to `1d68e72`
  with this note. See the v0.8.1 changelog entry.
