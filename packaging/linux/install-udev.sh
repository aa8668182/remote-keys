#!/bin/sh
# Install the RemoteKeys udev rule. Run with sudo.
set -e
if [ "$(id -u)" != 0 ]; then
  echo "请使用 sudo 运行：sudo sh $0" >&2
  exit 1
fi
dir=$(dirname "$0")
install -m 644 "$dir/70-remote-keys.rules" /etc/udev/rules.d/70-remote-keys.rules
echo uinput > /etc/modules-load.d/remote-keys-uinput.conf
modprobe uinput
udevadm control --reload-rules
udevadm trigger --subsystem-match=input --subsystem-match=misc
echo "udev 规则已安装。"
