ARG BUILD_FROM
FROM $BUILD_FROM
RUN apk add --no-cache tzdata
COPY dj.py /dj.py
CMD [ "python3", "-u", "/dj.py" ]
