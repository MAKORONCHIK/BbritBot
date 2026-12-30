FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 coach && install -d -m 700 -o coach -g coach /app/data
COPY coach ./coach
COPY materials ./materials
USER coach
CMD ["python", "-m", "coach"]
