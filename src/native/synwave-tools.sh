#!/bin/sh
# SYNWAVE - synwave-tools: the programs of SYNWAVE-TOOLS as installed by src/native (data streams only, no radio).
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>. GPL-3.0-or-later.
[ -n "$1" ] || { echo "usage: synwave-tools receiver|player|reception|inspector|convert|discover|... [options]" >&2; exit 2; }
tool=$1
shift
here=$(dirname "$(readlink -f "$0")")
[ -n "${SYNWAVE_RX+set}" ] || export SYNWAVE_RX="$here/synwave-rx"
PYTHONPATH="$here/../lib/synwave-tools" exec python3 -m "synwave_tools.$tool" "$@"
