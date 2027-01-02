# Server image of the local trial (see docs/TRIAL_SERVER_MODE_VI.md). Not for production.
FROM python:3.12-slim

WORKDIR /srv
COPY requirements-server.txt ./
RUN pip install --no-cache-dir -r requirements-server.txt
COPY VERSION alembic_server.ini ./
COPY src/centermanager ./src/centermanager
COPY src/centermanager_server ./src/centermanager_server
COPY trial/fake_data.py ./trial/fake_data.py

ENV PYTHONPATH=/srv/src PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# The services resolve their runtime folder when they are created. A new volume
# takes the owner of the folder it is mounted on.
RUN useradd --create-home trial && mkdir runtime files && chown trial runtime files
USER trial

CMD ["sh", "-c", "alembic -c alembic_server.ini upgrade head && exec uvicorn --factory centermanager_server.app:create_app --host 0.0.0.0 --port 8000 --workers 1 --timeout-keep-alive 75"]
