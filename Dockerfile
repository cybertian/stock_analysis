FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV STOCK_APP_HOST=0.0.0.0
ENV STOCK_APP_DATA_DIR=/app/data
ENV STOCK_APP_OUTPUTS_DIR=/app/outputs
ENV STOCK_APP_STATE_DIR=/app/state
ENV STOCK_APP_USE_PRECOMPUTED_SCREENS=1

WORKDIR /app

ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
ARG PIP_TRUSTED_HOST=mirrors.aliyun.com

RUN set -eux; \
    find /etc/apt -type f \( -name "*.sources" -o -name "*.list" \) -print0 \
      | xargs -0 sed -i \
        -e 's|http://deb.debian.org/debian|https://mirrors.aliyun.com/debian|g' \
        -e 's|http://security.debian.org/debian-security|https://mirrors.aliyun.com/debian-security|g' \
        -e 's|http://deb.debian.org/debian-security|https://mirrors.aliyun.com/debian-security|g'; \
    apt-get update; \
    apt-get install -y --no-install-recommends libgomp1; \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -i "${PIP_INDEX_URL}" --trusted-host "${PIP_TRUSTED_HOST}" -r /app/requirements.txt

COPY stock_analysis_app /app/stock_analysis_app
COPY scripts /app/scripts
COPY src /app/src

RUN mkdir -p /app/data /app/outputs /app/state

EXPOSE 8765

CMD ["python", "stock_analysis_app/app.py", "8765"]
