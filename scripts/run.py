"""Single-command runner: applies Alembic migrations and launches Uvicorn."""

import os
from pathlib import Path
import sys

from alembic import command
from alembic.config import Config
import uvicorn

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def run_migrations() -> None:
    """Apply pending Alembic migrations before starting the API server."""
    alembic_cfg = Config(str(ROOT_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(ROOT_DIR / "alembic"))
    command.upgrade(alembic_cfg, "head")


def main() -> None:
    """Run migrations and boot FastAPI via Uvicorn."""
    run_migrations()
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("app.main:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
