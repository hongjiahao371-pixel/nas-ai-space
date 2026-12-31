#!/bin/sh
# Run once as a NAS administrator. No Docker login, HTTP listener, or access to the media directory.
set -eu
cd "$(dirname "$0")"
name=nas-ai-space-upk-ops
lib=/usr/local/lib/$name
units=/etc/systemd/system
test "$(id -u)" -eq 0 || { echo '请使用 sudo 运行本脚本' >&2; exit 1; }
case "${1:-install}" in
    remove)
        systemctl disable --now "$name.socket" "$name.service"
        for path in "$units/$name.service" "$units/$name.socket" "$lib/agent.py"; do
            if [ -f "$path" ]; then unlink "$path"; fi
        done
        systemctl daemon-reload
        echo '已移除资源代理。应用仍可运行，已设的容器上限保持至下次重建。'
        exit 0 ;;
    install) ;;
    *) echo 'usage: install.sh [install|remove]' >&2; exit 2 ;;
esac
test -S /run/docker.sock
test "$(stat -c '%G' /run/docker.sock)" = docker
test -x /usr/bin/python3
/usr/bin/python3 -IB -c 'import sys; assert sys.version_info >= (3, 10)'
# Only install for an existing UGOS package, never the standalone Compose project.
work=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' nasaispace-app-1)
printf '%s\n' "$work" | grep -Eq '^/volume[0-9]+/@appstore/com\.jvsheng\.nasaispace$'
test -f "$work/config.json"
test ! -L /run/nas-ai-space-upk
test ! -L "$lib"
install -d -o root -g root -m 0755 "$lib" /run/nas-ai-space-upk
install -o root -g root -m 0644 agent.py "$lib/agent.py"
for ext in socket service; do
    install -o root -g root -m 0644 "$name.$ext" "$units/$name.$ext"
done
systemctl daemon-reload
systemctl enable "$name.socket" "$name.service"
systemctl restart "$name.socket" "$name.service"
systemctl is-active "$name.socket" "$name.service"
test -S /run/nas-ai-space-upk/ops.sock
