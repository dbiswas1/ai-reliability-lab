# One small image for the three pieces of application code in the lab:
# the assistant API, the retrieval service and the ingestion job.
# Which one runs is decided by the command in each manifest.
FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
USER 10001
EXPOSE 8000
