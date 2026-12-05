FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    WERSS_OCR_PORT=3390 \
    WERSS_OCR_BIND=0.0.0.0

RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY ocr_service.py .
RUN pip install --no-cache-dir rapidocr_onnxruntime==1.4.4

EXPOSE 3390
CMD ["python", "ocr_service.py"]
