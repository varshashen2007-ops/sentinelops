from __future__ import annotations

import uvicorn

from backend.api.app import app
from backend.config import settings

__all__ = ["app"]


if __name__ == "__main__":
    uvicorn.run(
        "backend.api.app:app",
        host=settings.host,
        port=settings.port,
        reload=settings.environment == "development",
    )
