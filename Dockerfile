FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && useradd -r -u 10002 vp && mkdir /data && chown vp /data
COPY panel ./panel
USER vp
CMD ["python", "-m", "panel"]
