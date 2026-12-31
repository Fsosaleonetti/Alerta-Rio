FROM python:3.12-slim

WORKDIR /app

COPY bot.py .

ENV PYTHONUNBUFFERED=1 \
    OUTPUT_HTML_PATH=/app/dist/index.html

EXPOSE 8080

CMD ["sh", "-c", "python bot.py --dry-run && python -m http.server 8080 --directory /app/dist"]
