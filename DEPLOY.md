# Deployment map

Start with the offline demo. The deployment below is optional. Read the scripts before running them. Use a dedicated Ubuntu 24.04 VM with systemd, Python 3.12, python3-venv, sudo, curl and a verified SSH connection. Provision a dedicated non-login user named spotlabtg with its own group.

1. Install the root-owned Python venv at /opt/spotlab-tg/venv with monitor/requirements.txt. Copy telegram/client.py, spotlab.py and settings.json under /opt/spotlab-tg. Copy monitor/ there too, including sizing.py. Keep code writable only by the administrator.
2. Install telegram_setup.py as /usr/local/sbin/spotlab-telegram-setup and telegram/launcher.py as /usr/local/sbin/spotlab-telegram. Both are root-owned mode 700. Run sudo /usr/local/sbin/spotlab-telegram-setup and sudo /usr/local/sbin/spotlab-telegram login over an interactive terminal. Do not put codes in command arguments. Host-key encryption does not protect secrets from the host administrator.
3. Copy the shape of monitor/channels.json to /etc/spotlab-channels.json, replace the synthetic keys with authorized marked channel IDs and keep the profile names. Use root:spotlabtg and mode 640. The system service uses this external file. The checked-in examples support only offline testing.
4. From the repository root run sudo bash control/install-hermes.sh on a fresh host. Then run sudo bash control/install.sh. The latter provisions controller permissions and starts the monitor. Run sudo systemctl enable spotlab-monitor for boot persistence. Verify status before connecting the bot.
5. Follow [activation instructions](control/README.md). Use the [monitor guide](monitor/README.md) and [experiment guide](monitor/PAPER.md) to understand the results. Keep user session and model authorization separate. The optional manual practice service runs under a separate personal account with the repository at ~/spotlab.

The release archive contains the project source only. The original host used private local launchers. Direct server commands above replace them to keep machine-specific details out of Git.
