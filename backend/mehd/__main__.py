"""Run the daemon: python -m mehd"""

import uvicorn

from .app import create_app
from .config import Settings
from .health import setup_logging


def main() -> None:
    setup_logging()
    settings = Settings.from_env()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
