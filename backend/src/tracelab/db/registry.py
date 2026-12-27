"""Imports every model module so metadata is complete for Alembic.

Alembic autogenerate only sees tables whose modules have been imported. Keeping
this in one place means a new module must be registered here, which is a
reviewable one-line diff rather than a mysterious missing table.
"""

from __future__ import annotations

from tracelab.audit import models as audit_models
from tracelab.datasets import models as dataset_models
from tracelab.runs import models as run_models
from tracelab.targets import models as target_models
from tracelab.tenancy import models as tenancy_models

__all__ = [
    "audit_models",
    "dataset_models",
    "run_models",
    "target_models",
    "tenancy_models",
]
