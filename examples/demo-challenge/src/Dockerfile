FROM alpine:3.23

RUN apk add --no-cache bash socat && adduser -D -H ctf

WORKDIR /challenge
COPY shell.sh /challenge/shell.sh
COPY docker-entrypoint.sh /docker-entrypoint.sh
RUN chmod 755 /challenge/shell.sh /docker-entrypoint.sh

EXPOSE 1337
ENTRYPOINT [ "/docker-entrypoint.sh" ]
