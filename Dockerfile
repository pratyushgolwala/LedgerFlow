FROM python:3.14-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ backend/
COPY ingestion/ ingestion/
COPY shared/ shared/
COPY dbt_ledgerflow/ dbt_ledgerflow/
COPY scripts/ scripts/
RUN chmod +x scripts/run_pipeline.sh

EXPOSE 8000

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
