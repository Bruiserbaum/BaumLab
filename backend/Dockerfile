FROM rclone/rclone:1.68 AS rclone

FROM python:3.12-slim

# rclone uploads backups to B2 / SMB / SFTP / local destinations
COPY --from=rclone /usr/local/bin/rclone /usr/local/bin/rclone

# nmap + arp-scan for network discovery
RUN apt-get update && apt-get install -y --no-install-recommends \
    nmap \
    arp-scan \
    iputils-ping \
    && rm -rf /var/lib/apt/lists/*

# Unbuffered output: log lines reach `docker logs` (and Syslog) as they happen, and the last
# lines before a crash aren't lost in a buffer
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Build stamp shown next to the version, so you can tell which deploy is running
RUN date -u +"%Y-%m-%dT%H:%M:%SZ" > /app/BUILD_TIME

# One process on purpose: the scheduler, syslog/SMTP listeners and in-memory job state live in it.
# No --reload (a dev setting: it watches /app, data folder included, and restarts mid-job).
# Graceful shutdown is capped so open terminal sessions can't hold a redeploy up.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "20"]
