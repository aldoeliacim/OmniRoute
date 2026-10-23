FROM python:3.12-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

RUN useradd --create-home --uid 10001 leadops
WORKDIR /app
COPY --chown=leadops:leadops src /app/src
USER leadops

ENTRYPOINT ["python", "-m", "leadops.egress_proxy"]
CMD ["--host", "0.0.0.0", "--port", "3128"]
