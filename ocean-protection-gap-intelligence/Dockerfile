FROM python:3.12-slim

WORKDIR /app
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend ./backend
COPY frontend ./frontend
COPY scripts ./scripts
COPY tutorials ./tutorials

ENV PYTHONPATH=/app \
    OCEAN_LLM=off \
    CHAT_AGENT_ENABLED=false \
    AGENTS_WARM=0 \
    AWS_EC2_METADATA_DISABLED=true

EXPOSE 8080
CMD ["python", "scripts/run_portfolio_demo.py", "--host", "0.0.0.0", "--port", "8080"]
