"""Failure diagnosis (v0.6.0): find where and why a case failed.

``taxonomy`` is the vocabulary, ``analyzers`` the pure deterministic stage,
``service`` the stored-rows-to-wire layer, and (stage 4) ``attributor`` the
optional model stage whose claims are validated against the evidence here.
"""

from __future__ import annotations
