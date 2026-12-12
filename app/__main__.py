"""Start the service: python -m app"""

import os

import uvicorn

from .logging_config import setup_logging


def main() -> None:
    setup_logging()
    uvicorn.run(
        "app.main:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        log_config=None,  # keep our JSON logging configuration
        access_log=False,  # the app writes its own structured access log
    )


if __name__ == "__main__":
    main()
