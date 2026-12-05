FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    WERSS_OCR_PORT=3390 \
    WERSS_OCR_BIND=0.0.0.0

# 使用 headless OpenCV，避免依赖 apt 的 libGL（部分服务器访问 Debian 镜像会超时）。
# rapidocr 的依赖显式安装，最后用 --no-deps 安装本体，防止它把 opencv-python 再装回来。
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
RUN pip install --no-cache-dir -i "$PIP_INDEX_URL" \
      "pyclipper>=1.2.0" \
      "numpy<3" \
      "six>=1.15.0" \
      "Shapely>=1.7.1,!=2.0.4" \
      PyYAML Pillow onnxruntime tqdm opencv-python-headless \
 && pip install --no-cache-dir -i "$PIP_INDEX_URL" --no-deps rapidocr_onnxruntime==1.4.4

WORKDIR /app
COPY ocr_service.py .

EXPOSE 3390
CMD ["python", "ocr_service.py"]
