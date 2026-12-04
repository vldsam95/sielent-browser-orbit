FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --disable-pip-version-check --no-cache-dir -r requirements.txt
COPY social ./social
RUN chmod -R a=rX /app/social
USER 10001:33
CMD ["uvicorn","social.main:app","--uds","/run/socialos/http.sock","--forwarded-allow-ips=*","--no-access-log","--limit-concurrency","100"]
