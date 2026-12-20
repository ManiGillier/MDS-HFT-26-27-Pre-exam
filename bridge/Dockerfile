FROM python:3.13-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY telnet_client.py parser.py bridge.py ./

CMD ["python", "bridge.py"]
