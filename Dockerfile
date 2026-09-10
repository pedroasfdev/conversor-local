FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# libs nativas: freetds p/ pymssql, libpq p/ psycopg2, gcc p/ builds sem wheel
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        freetds-dev \
        libpq-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .

# perfis salvos e planilhas geradas — monte volumes nestes caminhos
RUN mkdir -p /app/profiles /app/saida /app/data

EXPOSE 5000

# 1 worker (JOBS e filas de SSE vivem em memória do processo) + threads p/ concorrência.
# timeout 0: conexões SSE ficam abertas indefinidamente.
CMD ["gunicorn", \
     "--bind", "0.0.0.0:5000", \
     "--workers", "1", \
     "--threads", "16", \
     "--worker-class", "gthread", \
     "--timeout", "0", \
     "--access-logfile", "-", \
     "--error-logfile", "-", \
     "app:app"]
