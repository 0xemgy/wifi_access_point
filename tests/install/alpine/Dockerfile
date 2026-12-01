# Alpine with OpenRC as init: stands in for the Proxmox Alpine LXC template (installer system test).
FROM alpine:3.22
RUN apk add --no-cache openrc busybox-openrc iproute2 \
 && sed -i -e 's/^#\?rc_sys=.*/rc_sys="docker"/' \
           -e 's/^#\?rc_provide=.*/rc_provide="loopback net"/' \
           -e 's/^#\?rc_crashed_stop=.*/rc_crashed_stop=NO/' \
           -e 's/^#\?rc_crashed_start=.*/rc_crashed_start=YES/' /etc/rc.conf \
 && sed -i 's/^tty/#tty/' /etc/inittab
# syslog is deliberately not enabled here: install.sh must enable it.
CMD ["/sbin/init"]
