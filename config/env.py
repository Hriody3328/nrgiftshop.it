"""Environment loading. Real environment variables always win over `.env`."""

from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()

# Set DJANGO_READ_DOTENV=0 to ignore the .env file (used by tests of required keys).
if env.bool("DJANGO_READ_DOTENV", default=True):
    _env_file = BASE_DIR / ".env"
    if _env_file.is_file():
        environ.Env.read_env(_env_file)
