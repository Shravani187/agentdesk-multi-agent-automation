# Builds the dashboard and serves it with the API from one container ($PORT or 7860).
# WITH_ML=1 also installs PyTorch + the LoRA adapter so triage runs on the fine-tuned model
# (needs ~1.5 GB RAM: fine on Hugging Face Spaces, too big for 512 MB free tiers).
FROM node:20-slim AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ARG WITH_ML=0
ENV PYTHONUNBUFFERED=1
WORKDIR /app/backend
COPY backend/requirements*.txt ./
RUN pip install --no-cache-dir -r requirements.txt && if [ "$WITH_ML" = "1" ]; then pip install --no-cache-dir -r requirements-ml.txt; fi
COPY backend/ .
COPY finetune/ /app/finetune/
COPY --from=web /web/dist /app/frontend/dist
RUN mkdir -p data && chmod -R 777 /app
EXPOSE 7860
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860}"]
