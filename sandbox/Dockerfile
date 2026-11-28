FROM python:3.12-slim-bookworm
RUN sed -i s,http://deb.debian.org,https://deb.debian.org,g /etc/apt/sources.list.d/debian.sources && apt-get -o Acquire::Retries=0 -o Acquire::https::Timeout=15 update && apt-get install -y --no-install-recommends g++ && rm -rf /var/lib/apt/lists/*
COPY worker.py /opt/sandbox/worker.py
COPY python_diagnostic.py /opt/sandbox/python_diagnostic.py
ENTRYPOINT ["python3", "-I", "-B", "/opt/sandbox/worker.py"]
