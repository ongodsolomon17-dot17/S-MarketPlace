FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 HF_HOME=/srv/hf
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
# download the model while building, so the service starts fast and needs no internet at run time
RUN SIGLIP_TOKEN=build python -c "import app; app.load()"
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
