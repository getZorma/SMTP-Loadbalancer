FROM python:3.12-slim-bookworm

# Feste IDs, damit die Mail-Warteschlange auf dem Volume Image-Updates übersteht
RUN groupadd -g 2500 postfix && groupadd -g 2501 postdrop \
 && useradd -u 2500 -g postfix -d /var/spool/postfix -s /usr/sbin/nologin postfix \
 && apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      postfix dovecot-core unbound ca-certificates openssl tzdata gzip \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY app/smtplb /opt/smtplb/smtplb
ENV PYTHONPATH=/opt/smtplb PYTHONUNBUFFERED=1 DATA_DIR=/data
RUN printf '#!/bin/sh\nexec python -m smtplb "$@"\n' > /usr/local/bin/smtplb && chmod +x /usr/local/bin/smtplb

VOLUME /data
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import os,urllib.request as u;b=os.environ.get('HTTP_BIND','0.0.0.0');h='127.0.0.1' if b in ('','0.0.0.0','::') else b;h='[%s]'%h if ':' in h else h;u.urlopen('http://%s:%s/api/health'%(h,os.environ.get('HTTP_PORT','8443')),timeout=4)"
ENTRYPOINT ["python", "-m", "smtplb"]
CMD ["run"]
