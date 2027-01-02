# Server image of a real installation, built by cm.sh (see docs/DEPLOY_SERVER_VI.md).
# Nothing secret goes in: the container gets its settings when it starts.
FROM python:3.12-slim

# Two folders deep: centermanager_migrate refuses to report into the parent of its code.
WORKDIR /opt/centermanager/server
COPY requirements-server.txt ./
RUN pip install --no-cache-dir -r requirements-server.txt
COPY VERSION alembic.ini alembic_server.ini ./
COPY src/centermanager ./src/centermanager
COPY src/centermanager_server ./src/centermanager_server
# For `cm.sh import` and `python -m centermanager_migrate files`, which have to reach the
# database and the files. The migrations of the old app bring its data up to date.
COPY src/centermanager_migrate ./src/centermanager_migrate
COPY migrations ./migrations

ENV PYTHONPATH=/opt/centermanager/server/src PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# A fixed number, because the folder of the files on the host belongs to it.
# The services resolve their runtime folder when they are created.
RUN useradd --uid 10001 --create-home centermanager \
    && install -d -o centermanager runtime /srv/files
USER 10001:10001

# One worker: the sign-in limits and the list of changes live in the memory of one process.
# No --proxy-headers: only client_address.py decides whose address a request has.
# Migrations are a step of cm.sh, never of a start.
# The app keeps an unused connection for 60 seconds, so the server must do so for longer.
CMD ["uvicorn", "--factory", "centermanager_server.app:create_app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-proxy-headers", "--timeout-keep-alive", "75"]
