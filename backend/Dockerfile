FROM python:3.13-slim

# Fail closed: production validation (auth on, workspaces on, explicit CORS,
# strong JWT secret, live LLM mode) runs unless the operator overrides APP_ENV.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN useradd --create-home --uid 10001 apex && mkdir -p /app/data/uploads && chown -R apex:apex /app
USER apex

# Use PORT environment variable injected by the platform, default to 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
