"""Retention (v0.8.0, M17): per-project keep-N-days windows over traces and
runs, with a dry-run plan that deletes nothing and an apply that deletes
exactly the planned rows (and is itself audit-logged)."""
