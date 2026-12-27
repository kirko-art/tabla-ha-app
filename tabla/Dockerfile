ARG BUILD_FROM
FROM ${BUILD_FROM}
RUN pip3 install --no-cache-dir openpyxl==3.1.5
COPY app /app
WORKDIR /app
CMD ["python3", "-u", "/app/server.py"]
