FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY recognizer ./recognizer
ENV FEEDBACK_DIR=/data/feedback CACTUS_TELEMETRY=0
VOLUME /data
EXPOSE 8000
CMD ["uvicorn", "recognizer.server:app", "--host", "0.0.0.0", "--port", "8000"]
