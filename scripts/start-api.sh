#!/bin/sh
# The API's start: migrate, then replace this shell with the server so the stop
# signal reaches it and it drains its workers instead of being killed when the
# stop timeout runs out.
#
# PYTHON_GIL=1 for the migration only: asyncpg's C extension hangs at
# connection-pool teardown under free-threaded Python 3.14, and `timeout` ends
# a migration that hangs there anyway. The server inherits PYTHON_GIL=0 from
# the image.
set -eu

MIGRATION_TIMEOUT_SECONDS=30

timeout "$MIGRATION_TIMEOUT_SECONDS" env PYTHON_GIL=1 alembic upgrade head
exec python -m app.http_server
