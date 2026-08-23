# بوت تليجرام لقتل توقيع SSL — صورة Docker جاهزة
# Build:  docker build -t ssl-unpin-bot .
# Run:    docker run -d --name ssl-unpin-bot -e BOT_TOKEN=123456:ABC... ssl-unpin-bot

FROM python:3.11-slim

# Java (لازمة لـ apktool و uber-apk-signer) + zip للفحوصات
RUN apt-get update \
    && apt-get install -y --no-install-recommends default-jre-headless \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir "python-telegram-bot>=21.6,<22"

COPY bot.py patcher.py apktool_2.6.1.jar uber-apk-signer-1.2.1.jar ./

# مجلد مؤقت لمعالجة الطلبات
ENV TMPDIR=/tmp
RUN mkdir -p /tmp/jobs

CMD ["python3", "bot.py"]
