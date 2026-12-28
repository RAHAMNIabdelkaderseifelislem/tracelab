/**
 * The one place the API asks what time it is.
 *
 * `TRACELAB_FIXED_NOW` pins the clock for the parity harness, which compares a
 * statistics window against a golden recorded on a particular day: without a
 * pinned clock the fixture stops being "recent" 24 hours after it was recorded,
 * and the gate fails for the wrong reason. The Python service reads the same
 * variable in `shared/src/tracelab_core/clock.py`.
 */
export function nowMs(): number {
  const fixed = process.env.TRACELAB_FIXED_NOW;
  if (fixed) {
    const parsed = Date.parse(fixed);
    if (!Number.isNaN(parsed)) return parsed;
  }
  return Date.now();
}
