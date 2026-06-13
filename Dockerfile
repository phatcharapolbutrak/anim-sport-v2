FROM python:3.11-slim

# System dependencies: ffmpeg for video, fonts for Thai text rendering
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    fonts-noto \
    fonts-noto-cjk \
    fonts-dejavu-core \
    fontconfig \
    certifi \
    && fc-cache -fv \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p output data

EXPOSE 8080

CMD ["python", "main.py"]
