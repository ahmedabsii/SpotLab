#!/bin/bash
# Ubuntu ARM VM. Run as administrator on a fresh machine after installing python3-venv and curl.
set -euo pipefail
id spotlabai >/dev/null 2>&1 || useradd -r -U -m -d /var/lib/spotlabai -s /usr/sbin/nologin spotlabai
chmod 700 /var/lib/spotlabai
sudo -Hu spotlabai bash -s <<'END'
set -euo pipefail
cd /var/lib/spotlabai
test ! -e release
curl --retry 2 -fsSL https://codeload.github.com/NousResearch/hermes-agent/tar.gz/refs/tags/v1.1.2 -o release.tgz
echo "286541abb2def8b508cc7b0e795efe30412b5e907cb4fb608f2a2d6c79ec908e  release.tgz" | sha256sum -c -
mkdir release
cd release
tar xzf ../release.tgz --strip-components=1
python3 -m venv .venv
.venv/bin/pip install uv
.venv/bin/uv python install 3.14.11
.venv/bin/uv venv --python 3.14.11 venv314
.venv/bin/uv pip install --python venv314/bin/python -e .
venv314/bin/python -c "import run_agent,openai"
END
