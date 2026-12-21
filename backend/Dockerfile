FROM python:3.11-slim AS base

WORKDIR /app

RUN pip install --no-cache-dir \
    fastapi \
    uvicorn[standard] \
    pyyaml \
    pydantic \
    langgraph \
    tree-sitter \
    docker \
    httpx

COPY backend/app ./app
COPY backend/pyproject.toml ./pyproject.toml
COPY backend/README.md ./

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
