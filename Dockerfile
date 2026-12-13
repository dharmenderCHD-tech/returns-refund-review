FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /app/instance \
    && if [ -f /app/instance/olist_customer_scenarios.sqlite3 ]; then \
         cp /app/instance/olist_customer_scenarios.sqlite3 \
            /app/olist_customer_scenarios.sqlite3; \
       fi

EXPOSE 5010
CMD ["sh", "-c", "python -m scripts.seed_demo && python run.py"]
