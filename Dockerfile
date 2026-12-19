FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=oscar_store.settings \
    CREWAI_VERBOSE=false

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libpq-dev libjpeg62-turbo-dev zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn psycopg2-binary redis

COPY . .

RUN mkdir -p /app/oscar-store/media /app/oscar-store/staticfiles /app/oscar-store/whoosh_index

EXPOSE 8000

CMD ["sh", "-c", "python oscar-store/manage.py migrate && python oscar-store/manage.py oscar_populate_countries --initial-only && gunicorn --chdir oscar-store oscar_store.wsgi:application --bind 0.0.0.0:8000 --workers 2 --timeout 90"]
