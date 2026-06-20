# gunicorn.conf.py — production config for ContentRadar
# Deploy: gunicorn -c gunicorn.conf.py app:app

bind             = "127.0.0.1:5055"
workers          = 2          # 2 * vCPU count (CX22 = 2 vCPU)
threads          = 4          # per-worker threads
worker_class     = "gthread"  # thread-based; compatible with Telethon asyncio+threading
timeout          = 300        # jobs take up to 3 min — must be < nginx proxy_read_timeout
graceful_timeout = 30
keepalive        = 5

accesslog = "-"               # stdout (captured by systemd journal)
errorlog  = "-"
loglevel  = "info"

# Increase for large HTML response (our inline HTML page)
limit_request_line   = 8190
limit_request_fields = 200
