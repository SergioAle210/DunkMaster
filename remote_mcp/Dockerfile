FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# El contexto de build será la carpeta remote_mcp/, así que
# todo se copia relativo a esa carpeta.
WORKDIR /app

# Copiamos e instalamos dependencias
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copiamos el código (server.py y cualquier __init__.py)
COPY . .

# Puerto para pruebas locales (Cloud Run inyecta $PORT)
EXPOSE 8000

# Ejecutamos el servidor vía Python (lee $PORT internamente)
CMD ["python", "server.py"]
