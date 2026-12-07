FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --uid 10001 --create-home app && mkdir /data && chown app:app /data
COPY vyshbuild/__init__.py vyshbuild/contracts.py vyshbuild/database.py vyshbuild/http.py ./vyshbuild/
COPY vyshbuild/gateway ./vyshbuild/gateway
USER app
EXPOSE 8000
CMD ["uvicorn", "vyshbuild.gateway.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
