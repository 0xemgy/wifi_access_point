# Debian 13 with systemd as PID 1: stands in for a Debian LXC container (installer system test).
FROM debian:trixie
ENV container=docker
RUN apt-get update \
 && apt-get install -y --no-install-recommends systemd systemd-sysv dbus iproute2 procps ca-certificates \
 && apt-get clean && rm -rf /var/lib/apt/lists/* \
 && systemctl mask getty@.service console-getty.service systemd-firstboot.service systemd-networkd-wait-online.service
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
