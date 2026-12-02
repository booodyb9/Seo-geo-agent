FROM python:3.12-slim
WORKDIR /app
COPY audit.py dashboard.py mcp_server.py mcp_http_server.py ./
COPY data ./data
ENV PORT=8000
EXPOSE 8000
CMD ["python3", "mcp_http_server.py", "--report", "data/report.json", "--host", "0.0.0.0"]
