# Airflow 2.10.5 + Playwright (Chromium) in one image
FROM apache/airflow:2.10.5-python3.11

# Browsers go to a shared folder so any container user can start them
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright

# 1) Linux libraries Chromium needs (root required)
USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
        libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libdbus-1-3 \
        libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 \
        libpango-1.0-0 libcairo2 libasound2 libatspi2.0-0 libx11-xcb1 libxshmfence1 \
        fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /opt/ms-playwright && chown airflow: /opt/ms-playwright

# 2) Python package + the Chromium browser (pandas is already in the Airflow image)
USER airflow
RUN pip install --no-cache-dir "playwright==1.49.1" \
    && python -m playwright install chromium \
    && chmod -R a+rx /opt/ms-playwright
