ARG PYTHON_VERSION=3.12
FROM python:${PYTHON_VERSION}-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends gcc pkg-config default-libmysqlclient-dev && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --create-home --uid 10001 dlsiis && mkdir /app/private /capturas /correo-datos \
    && mkdir -m 700 /app/backup && chown dlsiis:dlsiis /app/private /app/backup /capturas /correo-datos
COPY src ./src
COPY logo/svg ./logo/svg
COPY examples/backup-prueba-completo.zip ./examples/
USER dlsiis
CMD ["gunicorn", "--chdir", "src", "--bind", "127.0.0.1:8000", "gestion.wsgi:application"]
