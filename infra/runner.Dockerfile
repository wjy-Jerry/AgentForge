FROM python:3.12-slim
RUN pip install --no-cache-dir fastapi==0.165.0 httpx==0.29.0 uvicorn==0.55.0 pytest==9.2.0 pytest-cov==7.1.0 coverage==7.17.5 python-dotenv==1.2.4
WORKDIR /workspace
