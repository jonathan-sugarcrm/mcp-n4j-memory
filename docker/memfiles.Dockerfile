FROM python:3.12-slim

# memfiles: sidecar MCP server that edits the on-disk memory store.
# fastmcp matches the 2.x line that neo4j-agent-memory[mcp] requires (>=2.0.0,<3).
RUN pip install --no-cache-dir "fastmcp==2.14.7"

WORKDIR /app
COPY memfiles/__init__.py memfiles/store.py memfiles/server.py /app/memfiles/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import socket; s=socket.create_connection(('127.0.0.1', 8080), 5); s.close()" || exit 1

ENTRYPOINT ["python", "-m", "memfiles.server"]
