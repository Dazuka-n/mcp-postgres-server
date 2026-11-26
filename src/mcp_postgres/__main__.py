"""Entry point: ``python -m mcp_postgres`` or the ``mcp-postgres`` script."""

import uvicorn

from mcp_postgres.core.config import get_settings
from mcp_postgres.server.app import create_app


def main() -> None:
    """Run the server with uvicorn."""
    settings = get_settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
