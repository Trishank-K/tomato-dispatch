FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATABASE_PATH=/data/tomato.sqlite PORT=8000
RUN pip install --no-cache-dir uv==0.13.10 && useradd --system --uid 10001 tomato && mkdir /data && chown tomato /data
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY tomato ./tomato
USER tomato
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --retries=3 CMD python -c "import urllib.request,os; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/health',timeout=4)"
CMD ["sh", "-c", "exec .venv/bin/uvicorn tomato.main:app --host 0.0.0.0 --port \"$PORT\" --timeout-graceful-shutdown 10"]
