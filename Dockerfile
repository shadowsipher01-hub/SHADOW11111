FROM python:3.11-slim

WORKDIR /app

# System dependencies (useful for many hosted bots)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    ffmpeg \
    libffi-dev \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements and install
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy all bot files
COPY . .

# Create necessary folders
RUN mkdir -p hosted_bots bot_logs

# Run the master host bot
CMD ["python", "successful_modified.py"]
