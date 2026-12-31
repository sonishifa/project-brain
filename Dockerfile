# The shared server. Attach a permanent disk at /data, or notes are lost on every deploy.
FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.10 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable && useradd --create-home brain

COPY docker-start.sh /usr/local/bin/brain-start
RUN chmod 755 /usr/local/bin/brain-start && mkdir /data
EXPOSE 4747
CMD ["brain-start"]
