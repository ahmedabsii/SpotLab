#!/bin/sh
set -eu
cd "$(dirname "$0")"
python -m unittest -v test_spotlab
(cd monitor && python -m unittest -v)
(cd control && python -m unittest -v)
python monitor/demo.py
