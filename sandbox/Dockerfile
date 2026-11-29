FROM python:3.12.3-slim-bookworm@sha256:afc139a0a640942491ec481ad8dda10f2c5b753f5c969393b12480155fe15a63
RUN sed -i s,http://deb.debian.org,https://deb.debian.org,g /etc/apt/sources.list.d/debian.sources && apt-get -o Acquire::Retries=0 -o Acquire::https::Timeout=15 update && apt-get install -y --no-install-recommends g++ && rm -rf /var/lib/apt/lists/*
RUN ln -sf /usr/local/bin/python3 /usr/bin/python3 && /usr/bin/python3 -c 'import sys; assert sys.version_info[:3] == (3, 12, 3)'
COPY worker.py /opt/sandbox/worker.py
COPY python_diagnostic.py /opt/sandbox/python_diagnostic.py
ENTRYPOINT ["python3", "-I", "-B", "/opt/sandbox/worker.py"]
