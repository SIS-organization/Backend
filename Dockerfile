# Imaginea backend-ului (KAN-89). Construită de docker-compose.yml; manual:
#   docker build -t usv-sport-backend .
FROM python:3.13-slim

# Fără fișiere .pyc și cu logurile afișate imediat.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Întâi doar pachetele: stratul se refolosește cât timp requirements.txt nu se schimbă.
COPY requirements.txt .
RUN pip install -r requirements.txt

# Codul aplicației, migrările și datele de test (vezi și .dockerignore).
COPY app ./app
COPY database ./database
COPY docker ./docker
COPY alembic.ini .

# Serverul rulează cu un utilizator obișnuit, nu cu root.
RUN useradd --system --no-create-home --uid 10001 appuser
USER appuser

EXPOSE 8000
CMD ["python", "docker/start.py"]
