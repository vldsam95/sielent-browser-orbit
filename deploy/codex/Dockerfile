FROM python:3.12-slim AS fetch
WORKDIR /build
COPY fetch.py ./
RUN python fetch.py
FROM python:3.12-slim
COPY --from=fetch /build/codex /usr/local/bin/codex
COPY catalog.py /opt/
RUN python /opt/catalog.py
RUN useradd --no-log-init -u 10001 --create-home drafter && install -d -m0700 -o drafter -g drafter /home/drafter/.codex /run/bridge && mkdir /work
COPY bridge.py callback.py /opt/
USER drafter
WORKDIR /work
ENV PYTHONDONTWRITEBYTECODE=1
CMD ["python","/opt/bridge.py"]
