#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
id spotlabctl >/dev/null 2>&1 || useradd -r -U -M -s /usr/sbin/nologin spotlabctl
install -d -o spotlabtg -g spotlabctl -m 2750 /var/lib/spotlab-view
install -d -o spotlabctl -g spotlabtg -m 0750 /var/lib/spotlab-control
install -d -m755 /opt/spotlab-control
install -m644 bot.py guided.py explain.py orders.py reviews.py preferences.py channel_admin.py /opt/spotlab-control/
install -m700 setup.py /usr/local/sbin/spotlab-bot-setup
install -m644 spotlab*.service spotlab*.socket ../monitor/spotlab-monitor.service /etc/systemd/system/
install -m644 ../monitor/{dashboard,journal,sizing,exits,tickets,backtest,interpret,audit,replay_entry,replay_window,summary,listener,pipeline,review,registry,templates,learning,instrument,market,paper,signals}.py /opt/spotlab-tg/monitor/
systemctl daemon-reload
systemctl enable --now spotlab-explain.socket
systemctl restart spotlab-monitor
