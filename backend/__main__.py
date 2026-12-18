from __future__ import annotations

import uvicorn

from .config import BackendConfig


def main() -> None:
    cfg = BackendConfig()
    uvicorn.run(
        "backend.app:app",
        host=cfg.host,
        port=cfg.port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
