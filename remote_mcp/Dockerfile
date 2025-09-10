FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# The build context is the remote_mcp/ folder, so everything is copied relative to it.
WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code (server.py and any __init__.py)
COPY . .

# Port for local testing (Cloud Run injects $PORT at runtime)
EXPOSE 8000

# Start the HTTP MCP-like server (it reads $PORT internally)
CMD ["python", "server.py"]
