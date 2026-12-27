FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY requirements.txt requirements-lock.txt ./
RUN pip install --no-cache-dir -r requirements.txt -c requirements-lock.txt

COPY . .
RUN useradd --create-home app && mkdir -p data && chown -R app data samples
USER app

EXPOSE 8000
# The API is reachable from outside the container, so it refuses to start without keys.
ENV OPS_ONBOARD_REQUIRE_AUTH=1
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/ready', timeout=2)"]
CMD ["uvicorn", "ops_onboard.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
