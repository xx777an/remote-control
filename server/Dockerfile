# Build from the repository root:
#   docker build -f server/Dockerfile -t yuankong-server .
FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir cryptography
COPY server/rtc_server.py server/rtc_server_init.py server/rtc_server_net.py server/show_access_token.py /app/
COPY spikes/windows-client-lan/rtc_directory.py spikes/windows-client-lan/rtc_relay.py /app/
COPY tools/rtc_account.py /app/
VOLUME ["/data"]
EXPOSE 9085 9443 9450 9450/udp
ENTRYPOINT ["python", "-u", "-B", "/app/rtc_server.py", "--config", "/data/server.json", "--app-root", "/app"]
