FROM python:3.12-slim

WORKDIR /app

# Dépendances système
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Dépendances Python, même résolution que celle vérifiée pour la release
COPY requirements.lock .
RUN python -m pip install --no-cache-dir --require-hashes -r requirements.lock \
    && python -m pip check \
    && python -m pip uninstall -y pip

# Version et code source
COPY VERSION ./VERSION
COPY app/ ./app/

# V1-14 : utilisateur non-root
RUN adduser --disabled-password --gecos '' --uid 1001 appuser
USER appuser

# Port
EXPOSE 8000

# Healthcheck
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

# Démarrage
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
