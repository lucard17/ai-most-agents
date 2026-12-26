FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 MEM0_TELEMETRY=false
WORKDIR /app
RUN pip install "mem0ai==2.2.1" "qdrant-client" "mcp>=1.9,<2" "uvicorn" "fastapi"
COPY server.py .
EXPOSE 8780
CMD ["python", "server.py"]
