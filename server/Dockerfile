FROM python:3.11-slim
WORKDIR /app
COPY server.py .
COPY directory.html .
COPY error.html .
EXPOSE 6969
CMD ["python", "server.py", "/app/content/public"]
