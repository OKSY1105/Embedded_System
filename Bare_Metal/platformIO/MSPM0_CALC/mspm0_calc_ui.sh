#!/usr/bin/env bash
# One command for the MSPM0 operation page (Ubuntu on WSL2): attaches the
# LP-MSPM0C1104 XDS110 (0451:bef3) and the Nucleo ST-LINK (0483:374b) to WSL,
# then runs pc/mspm0_calc_ui.py, which opens the page on the Windows screen.
# Usage: bash mspm0_calc_ui.sh [options of pc/mspm0_calc_ui.py]
# Stop with Ctrl+C in this terminal.
# USB attach uses the 8bit SoC script (host usbipd-win called from Ubuntu);
# WSL_USB overrides its path.
set -u
here=$(cd "$(dirname "$0")" && pwd)
usb=${WSL_USB:-/home/sean/Basic_SoC_implementation/6_SoC/8bit_SoC/scripts/wsl_usb.sh}

if pgrep -f 'pc/mspm0_calc_ui.py' >/dev/null; then
    echo "mspm0_calc_ui.py is already running; opening its page again (stop it with Ctrl+C in its terminal)"
    exec python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import mspm0_calc_ui as u; print(u.open_window("http://localhost:8770") or "open http://localhost:8770")' "$here/pc"
fi
if pgrep -af 'miniterm|calc_board_test|pc_tools/calc_ui.py' >/dev/null; then
    echo "ERROR: another program uses a serial port (miniterm, calc_board_test.py or the 8bit SoC calc_ui.py). Close it first:"
    pgrep -af 'miniterm|calc_board_test|pc_tools/calc_ui.py'
    exit 1
fi

bash "$usb" attach 0451:bef3 || { echo "ERROR: LP-MSPM0C1104 XDS110 (0451:bef3) not attached"; exit 1; }
bash "$usb" attach 0483:374b || echo "STM32 ST-LINK not attached: running without the LCD comparison"
for _ in $(seq 1 20); do ls /dev/ttyACM* >/dev/null 2>&1 && break; sleep 0.25; done

exec python3 -B "$here/pc/mspm0_calc_ui.py" "$@"
