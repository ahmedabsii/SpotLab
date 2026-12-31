# The image is an offline experiment, with no production session or service configuration.
FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements-telegram.txt ./
COPY monitor/requirements.txt monitor/
RUN python -m pip install --no-cache-dir -r monitor/requirements.txt && python -m pip check
COPY spotlab.py test_spotlab.py settings.json ./
COPY monitor/*.py monitor/settings.json monitor/channels.json monitor/
COPY control/bot.py control/guided.py control/test_guided.py control/explain.py control/test_control.py control/orders.py control/test_orders.py control/reviews.py control/test_reviews.py control/preferences.py control/channel_admin.py control/test_channel_admin.py control/
COPY verify.sh ./
USER 10001:10001
CMD ["python","monitor/demo.py"]
