# Ameixa node in a container. Build and run (the chain and the node's files stay in the "ameixa" volume):
#   docker build -t ameixa-node .
#   docker run -d --name ameixa --restart unless-stopped -p 8000:8000 -v ameixa:/ameixa ameixa-node
# See "Run the node in Docker" in README.md.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY requirements.txt /opt/ameixa-src/requirements.txt
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir --require-hashes -r /opt/ameixa-src/requirements.txt

COPY . /opt/ameixa-src
RUN rm -rf /opt/ameixa-src/venv /opt/ameixa-src/.git \
 && useradd --system --home /ameixa --shell /usr/sbin/nologin ameixa \
 && mkdir -p /ameixa && chown ameixa:ameixa /ameixa \
 && chmod 755 /opt/ameixa-src/docker/entrypoint.sh

USER ameixa
WORKDIR /ameixa
VOLUME /ameixa
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=10s --start-period=120s \
  CMD /opt/venv/bin/python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/status', timeout=5)"
ENTRYPOINT ["/opt/ameixa-src/docker/entrypoint.sh"]
