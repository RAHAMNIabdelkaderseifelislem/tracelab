"""`python -m tracelab.api` / `tracelab-api` entrypoint."""

from __future__ import annotations

import uvicorn

from tracelab.api.app import create_app
from tracelab.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(create_app(settings), host="0.0.0.0", port=8787, log_config=None)


if __name__ == "__main__":
    main()
