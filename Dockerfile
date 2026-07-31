FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY schema.sql queries.sql ./
COPY src ./src
COPY tests ./tests
COPY data ./data

ENTRYPOINT ["python", "src/load.py"]
CMD ["--input", "/app/data/data_pack.zip", "--schema", "/app/schema.sql", "--source-name", "internal-api", "--sync", "--report-dir", "/app/artifacts"]
