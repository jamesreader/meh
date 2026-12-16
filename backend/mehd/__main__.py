"""Run the daemon: python -m mehd"""

import asyncio

from .app import create_app
from .config import Settings
from .health import setup_logging
from .webhook import serve_both


def main() -> None:
    setup_logging()
    settings = Settings.from_env()
    asyncio.run(serve_both(create_app(settings), settings))


if __name__ == "__main__":
    main()
