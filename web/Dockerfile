FROM python:3.13-slim

WORKDIR /app

COPY server.py index.html app.js dashboard.js style.css ./

EXPOSE 80

CMD ["python", "server.py"]
