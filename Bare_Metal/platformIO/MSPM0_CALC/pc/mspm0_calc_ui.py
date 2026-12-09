#!/usr/bin/env python3
"""PC page for the MSPM0 operation selector (Bare_Metal/platformIO/MSPM0_CALC).

The page only takes the two numbers: when they change, it gives them to the
LP-MSPM0C1104, which keeps them. Everything else is done with the board's S2:
one press = next operation (ADD -> SUB -> MUL -> DIV -> POW -> GCD -> SQR -> ADD, starting at ADD,
taking effect 1 s after the press), two presses within 1 s = send the kept
numbers and the current operation to the FPGA, held 1 s or longer = check:
the operation line alone goes to the FPGA, which answers ERR NOARG when its
A,B are gone (Zybo BTN0 reset) and the result otherwise. The page shows the
selected operation, the numbers the MSPM0 keeps and what the FPGA keeps, but
cannot send. An MSPM0 reset (S1) shows by itself: the board sends its start
line again and has no numbers.

  PC page --"A,B"--> XDS110 backchannel (UART0, 115200 8N1) --> MSPM0 (keeps them)
  S2 x2: MSPM0 --"A,B" CR LF, "<op>" CR LF (software UART PA24, 115200 8E1)--> FPGA
  FPGA reply --> STM32 D0 --> LCD; the STM32 also prints "#n FPGA> <reply>"
  on its ST-LINK virtual COM (115200 8N1), which this page reads to compare
  the reply with the expected value.

Lines from the MSPM0 (src/main.c): "MSPM0_CALC ready OP ADD", "OP <op>",
"NUM <A,B>|none", "SENT <A,B> <op>", "PROBE <op>", "ERR NONUM",
"ERR LINE <why>". The page sends "?" at start to learn the selected
operation and the kept numbers.

Usage (Ubuntu on WSL2; attach the USB devices first, or use ../mspm0_calc_ui.sh):
  python3 pc/mspm0_calc_ui.py --list-ports
  python3 pc/mspm0_calc_ui.py [--mspm0-port /dev/ttyACMn] [--stm32-port /dev/ttyACMm|none]
  python3 pc/mspm0_calc_ui.py --fake      no hardware: fake MSPM0, FPGA and STM32
The page opens in a Windows Chrome/Edge app window (WSL interop); --no-open
leaves it to you (http://localhost:8770). Stop with Ctrl+C.
Only one program may use a serial port: close miniterm and the 8bit SoC calc_ui.py first.
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OPS = ("ADD", "SUB", "MUL", "DIV", "POW", "GCD", "SQR")
OP_PATTERN = "(" + "|".join(OPS) + ")"
# Domain errors still mean the FPGA has a valid pair of operands.
OPERAND_ERRORS = {
    "DIV": {"ERR DIV0"},
    "POW": {"ERR RANGE", "ERR OVER"},
    "SQR": {"ERR RANGE"},
}
XDS110_ID = (0x0451, 0xBEF3)        # LP-MSPM0C1104 on-board debug probe
STLINK_VID = 0x0483                 # Nucleo ST-LINK virtual COM
WIN_BROWSERS = ("/mnt/c/Program Files/Google/Chrome/Application/chrome.exe",
                "/mnt/c/Program Files (x86)/Google/Chrome/Application/chrome.exe",
                "/mnt/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
                "/mnt/c/Program Files/Microsoft/Edge/Application/msedge.exe")
STM_LINE_RE = re.compile(r"^#\d+ (?:FPGA> (.*)|(RX ERR|RX LONG)\b.*)$")
LOG_KEEP = 2000
ROWS_KEEP = 500


def expected_reply(a, b, op):
    """Calculator reply for valid A, B (-128..127), 8bit SoC 02_design/calculator.md 3-4."""
    if op == "ADD":
        return "ADD:%d" % (a + b)
    if op == "SUB":
        return "SUB:%d" % (a - b)
    if op == "MUL":
        return "MUL:%d" % (a * b)
    if op == "DIV":
        if b == 0:
            return "ERR DIV0"
        q = abs(a) // abs(b)        # quotient toward zero
        if (a < 0) != (b < 0):
            q = -q
        return "DIV Q:%d R:%d" % (q, a - q * b)
    if op == "POW":
        if b < 0:
            return "ERR RANGE"
        result = pow(a, b)
        return "POW:%d" % result if -32768 <= result <= 32767 else "ERR OVER"
    if op == "GCD":
        return "GCD:%d" % math.gcd(a, b)
    if op == "SQR":
        return "ERR RANGE" if a < 0 else "SQR:%d" % math.isqrt(a)
    raise ValueError("unknown operation: %s" % op)


def find_ports():
    """(xds110 backchannel, stlink) device paths by USB ID, None when absent."""
    from serial.tools import list_ports
    xds = []
    stlink = None
    for p in sorted(list_ports.comports(), key=lambda p: p.device):
        if (p.vid, p.pid) == XDS110_ID:
            xds.append(p)
        elif p.vid == STLINK_VID and stlink is None:
            stlink = p.device
    # The XDS110 has two serial ports; interface 0 is the "Application/User
    # UART" (backchannel to UART0), the other one is the auxiliary data port.
    back = [p.device for p in xds if (p.location or "").endswith(":1.0")]
    if back:
        return back[0], stlink
    return (xds[0].device if xds else None), stlink


def open_window(url):
    """Open the page on the Windows screen: an app window of Chrome or Edge,
    else the default browser. Returns a short description."""
    for exe in WIN_BROWSERS:
        if os.path.exists(exe):
            subprocess.Popen([exe, "--new-window", "--app=" + url], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return os.path.basename(exe)
    cmd = shutil.which("cmd.exe") or "/mnt/c/Windows/System32/cmd.exe"
    if os.path.exists(cmd):
        subprocess.Popen([cmd, "/c", "start", "", url], cwd="/mnt/c", stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return "default browser"
    return ""


# ---------------------------------------------------------------- fake board

class FakeBoard:
    """MSPM0 firmware, FPGA calculator and STM32 output without hardware.
    The FPGA reply uses separate rules for division, power, GCD and square
    root so the self test can compare against an independent calculation. fault: rem_sign_of_b (DIV with floor division, so the
    remainder takes the sign of B) or silent (no STM32 output).
    Every other send holds the STM32 lines back for 50 ms, so the page sees
    both orders of the reply and the MSPM0 "SENT" line.
    press_s2() follows the firmware: a second press within 1 s sends, else
    the operation moves 1 s after the press."""

    def __init__(self, fault=None):
        self.lock = threading.Lock()
        self.fault = fault
        self.op = 0
        self.numbers = None
        self.press_at = None
        self.timer = None
        self.mspm0_out = bytearray(b"MSPM0_CALC ready OP ADD\r\n")
        self.stm_out = bytearray(b"8bit SoC STM32 LCD receiver\r\n")
        self.stm_later = []            # (time, bytes) released into stm_out by FakePort.read
        self.sends = 0
        self.rx = b""
        self.ab = None
        self.n = 0

    def press_s2(self):
        with self.lock:
            now = time.monotonic()
            if self.press_at is not None and now - self.press_at <= 1.0:
                self.press_at = None
                self.timer.cancel()
                self._send()
            else:
                self.press_at = now
                self.timer = threading.Timer(1.0, self._single_press)
                self.timer.daemon = True
                self.timer.start()

    def _single_press(self):
        with self.lock:
            if self.press_at is None:
                return
            self.press_at = None
            self.op = (self.op + 1) % len(OPS)
            self.mspm0_out += ("OP %s\r\n" % OPS[self.op]).encode()

    def press_s2_long(self):
        """S2 held 1 s: the firmware checks when the hold reaches 1 s."""
        t = threading.Timer(1.0, self._probe_locked)
        t.daemon = True
        t.start()

    def _probe_locked(self):
        with self.lock:
            self._probe()

    def _probe(self):                   # called with the lock held
        op = OPS[self.op]
        self._to_fpga(op)
        self.mspm0_out += ("PROBE %s\r\n" % op).encode()
        self.sends += 1

    def press_btn0(self):
        """Zybo BTN0: the SoC restarts and the calculator forgets A,B (it sends nothing)."""
        with self.lock:
            self.ab = None

    def press_s1(self):
        """LaunchPad S1 (NRST): the MSPM0 restarts with ADD and no numbers."""
        with self.lock:
            if self.timer is not None:
                self.timer.cancel()
            self.press_at = None
            self.op = 0
            self.numbers = None
            self.mspm0_out += b"MSPM0_CALC ready OP ADD\r\n"

    def _send(self):                    # called with the lock held
        if self.numbers is None:
            self.mspm0_out += b"ERR NONUM\r\n"
            return
        op = OPS[self.op]
        self._to_fpga(self.numbers)
        self._to_fpga(op)
        self.mspm0_out += ("SENT %s %s\r\n" % (self.numbers, op)).encode()
        self.sends += 1

    def _fpga(self, line):
        m = re.fullmatch(r"(-?\d{1,3}),(-?\d{1,3})", line)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if -128 <= a <= 127 and -128 <= b <= 127:
                self.ab = (a, b)
                return None
            return "ERR RANGE"
        if self.ab is None:
            return "ERR NOARG"
        a, b = self.ab
        op = line.upper()
        if op == "ADD":
            return "ADD:%d" % (a + b)
        if op == "SUB":
            return "SUB:%d" % (a - b)
        if op == "MUL":
            return "MUL:%d" % (a * b)
        if op == "DIV":
            if b == 0:
                return "ERR DIV0"
            q = (a // b) if self.fault == "rem_sign_of_b" else math.trunc(a / b)
            return "DIV Q:%d R:%d" % (q, a - q * b)
        if op == "POW":
            if b < 0:
                return "ERR RANGE"
            product = 1
            for _ in range(b):
                product *= a
                # Magnitude cannot shrink for |a| >= 1. Keep -32768 valid.
                if abs(product) > 32768:
                    return "ERR OVER"
            return "ERR OVER" if product == 32768 else "POW:%d" % product
        if op == "GCD":
            x, y = abs(a), abs(b)
            if x == 0 or y == 0:
                return "GCD:%d" % max(x, y)
            return "GCD:%d" % next(d for d in range(min(x, y), 0, -1) if x % d == y % d == 0)
        if op == "SQR":
            if a < 0:
                return "ERR RANGE"
            return "SQR:%d" % max(n for n in range(12) if n * n <= a)
        return "ERR SYNTAX"

    def _to_fpga(self, line):
        reply = self._fpga(line)
        if reply is not None and self.fault != "silent":
            self.n += 1
            text = ("#%d FPGA> %s\r\n" % (self.n, reply)).encode()
            if self.sends % 2:
                self.stm_later.append((time.monotonic() + 0.05, text))
            else:
                self.stm_out += text

    def mspm0_write(self, data):
        with self.lock:
            self.rx += data
            while b"\n" in self.rx or b"\r" in self.rx:
                cut = min(i for i in (self.rx.find(b"\r"), self.rx.find(b"\n")) if i >= 0)
                line, self.rx = self.rx[:cut].decode("ascii", "replace"), self.rx[cut + 1:]
                if not line:
                    continue
                if len(line) > 15:
                    self.mspm0_out += b"ERR LINE long\r\n"
                elif line == "?":
                    self.mspm0_out += ("OP %s\r\nNUM %s\r\n" % (OPS[self.op], self.numbers or "none")).encode()
                elif line == "!":
                    self._send()
                elif line == "@":
                    self._probe()
                elif re.fullmatch(r"-?\d{1,3},-?\d{1,3}", line):
                    self.numbers = line
                    self.mspm0_out += ("NUM %s\r\n" % line).encode()
                else:
                    self.mspm0_out += b"ERR LINE format\r\n"


class FakePort:
    def __init__(self, board, side):
        self.board, self.side = board, side

    def write(self, data):
        if self.side == "mspm0":
            self.board.mspm0_write(data)

    def read(self, n=1):
        with self.board.lock:
            later = self.board.stm_later
            while later and later[0][0] <= time.monotonic():
                self.board.stm_out += later.pop(0)[1]
            buf = self.board.mspm0_out if self.side == "mspm0" else self.board.stm_out
            out = bytes(buf[:n])
            del buf[:n]
        if not out:
            time.sleep(0.005)
        return out

    def close(self):
        pass


# ---------------------------------------------------------------- page logic

class App:
    def __init__(self, mspm0, stm, fake_board, timeout, mspm0_name, stm_name):
        self.mspm0 = mspm0
        self.stm = stm
        self.fake = fake_board
        self.timeout = timeout
        self.mspm0_name = mspm0_name
        self.stm_name = stm_name
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.op = None                 # selected operation as last reported by the MSPM0
        self.stored = None             # numbers the MSPM0 keeps ("NUM" line), None = none
        self.mspm0_restarted = None    # time of the last MSPM0 start line after the page started
        # What the FPGA calculator keeps. It sends nothing on a BTN0 reset, so
        # this is learned from the replies: a sent pair -> "has", a check (S2
        # held) answered ERR NOARG -> "none", unknown at start.
        self.fpga_state = "unknown"    # unknown | has | none | kept (has A,B this page did not send)
        self.fpga_ab = None
        self.mspm0_seen = False
        self.rows = []
        # The FPGA reply (through the STM32) and the MSPM0 "SENT" line come at
        # about the same time, in either order: rows wait for a reply, and a
        # reply that comes first waits for its row, each up to the timeout.
        self.pending = []              # rows waiting for the STM32 line
        self.early = []                # (reply, time) that came before their SENT line
        self.log = []
        self.log_base = 0
        self.lcd_fail = 0
        self.alive = True

    def add_log(self, kind, text):
        with self.lock:
            self.log.append({"t": time.strftime("%H:%M:%S"), "kind": kind, "text": text})
            if len(self.log) > LOG_KEEP:
                drop = len(self.log) - LOG_KEEP
                del self.log[:drop]
                self.log_base += drop

    def reader(self, port, on_line):
        buf = b""
        while self.alive:
            try:
                data = port.read(64)
            except Exception as e:      # device unplugged
                self.add_log("bad", "포트 읽기 실패: %s" % e)
                return
            if not data:
                continue
            buf += data
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.rstrip(b"\r").decode("ascii", "replace")
                if line:
                    on_line(line)

    def write_mspm0(self, line):
        with self.write_lock:
            self.mspm0.write(line.encode("ascii") + b"\r\n")

    def _add_row(self, row):           # called with the lock held
        self.rows.append(row)
        if self.stm is not None:
            if self.early:
                self._match(row, self.early.pop(0)[0])
            else:
                self.pending.append(row)
        if len(self.rows) > ROWS_KEEP:
            del self.rows[:len(self.rows) - ROWS_KEEP]

    def on_mspm0_line(self, line):
        self.add_log("mspm0", line)
        m = re.match(rf"^MSPM0_CALC ready OP {OP_PATTERN}$", line)
        if m:                           # the MSPM0 (re)started: ADD, no numbers
            with self.lock:
                self.op = m.group(1)
                self.stored = None
                self.mspm0_restarted = time.strftime("%H:%M:%S")
                self.mspm0_seen = True
            self.add_log("bad", "MSPM0 보드가 다시 시작됨(reset): 저장된 숫자가 지워지고 연산이 ADD로 돌아감")
            return
        m = re.match(rf"^OP {OP_PATTERN}$", line)
        if m:
            with self.lock:
                self.op = m.group(1)
                self.mspm0_seen = True
            return
        m = re.match(rf"^PROBE {OP_PATTERN}$", line)
        if m:
            op = m.group(1)
            with self.lock:
                self.op = op
                self.mspm0_seen = True
                if self.fpga_state == "has":
                    a, b = (int(v) for v in self.fpga_ab.split(","))
                    exp = "%s 또는 ERR NOARG" % expected_reply(a, b, op)
                else:
                    exp = {"none": "ERR NOARG"}.get(self.fpga_state, "결과 또는 ERR NOARG")
                self._add_row({"n": len(self.rows) + 1, "t": time.strftime("%H:%M:%S"), "kind": "probe",
                               "line": "(숫자 없이 확인)", "op": op, "expected": exp, "lcd": None,
                               "verdict": None if self.stm is not None else "noLCD", "sent": time.monotonic()})
            return
        m = re.match(rf"^SENT (\S+) {OP_PATTERN}$", line)
        if m:
            a, b = (int(v) for v in m.group(1).split(","))
            op = m.group(2)
            with self.lock:
                self.op = op
                self.mspm0_seen = True
                self._add_row({"n": len(self.rows) + 1, "t": time.strftime("%H:%M:%S"), "kind": "send",
                               "line": m.group(1), "op": op, "expected": expected_reply(a, b, op), "lcd": None,
                               "verdict": None if self.stm is not None else "noLCD", "sent": time.monotonic()})
                if self.stm is None:      # no replies to learn from: assume the FPGA took them
                    self.fpga_state, self.fpga_ab = "has", m.group(1)
            return
        m = re.match(r"^NUM (\S+)$", line)
        if m:
            with self.lock:
                self.stored = None if m.group(1) == "none" else m.group(1)
                self.mspm0_seen = True
            return
        if line == "ERR NONUM":
            self.add_log("bad", "S2를 두 번 눌렀지만 보드에 저장된 숫자가 없어 보내지 않았습니다")
        elif line.startswith("ERR LINE"):
            self.add_log("bad", "MSPM0이 숫자 줄을 받지 않음: " + line)

    def on_stm_line(self, line):
        self.add_log("stm", line)
        if line.startswith("LCD_WRITE_FAIL"):
            with self.lock:
                self.lcd_fail += 1
            self.add_log("bad", "STM32 LCD 쓰기 실패")
            return
        m = STM_LINE_RE.match(line)
        if not m:
            return
        reply = m.group(1) if m.group(1) is not None else m.group(2)
        with self.lock:
            if self.pending:
                self._match(self.pending.pop(0), reply)
            else:
                self.early.append((reply, time.monotonic()))

    def _match(self, row, reply):      # called with the lock held
        row["lcd"] = reply
        if row["kind"] == "send":
            row["verdict"] = "ok" if reply == row["expected"] else "FAIL"
            # a valid number line was sent, so the FPGA keeps it (calculator.md 2)
            self.fpga_state, self.fpga_ab = "has", row["line"]
            return
        # check (S2 held): ERR NOARG means the FPGA's A,B are gone
        if reply == "ERR NOARG":
            self.fpga_state, self.fpga_ab = "none", None
            row["verdict"], row["why"] = "info", "FPGA에 A·B 없음 (reset으로 지워짐)"
        elif self.fpga_state == "has" and reply == expected_reply(
                *(int(v) for v in self.fpga_ab.split(",")), row["op"]):
            row["verdict"], row["why"] = "info", "FPGA에 A·B 유지 (%s)" % self.fpga_ab
        elif self.fpga_state in ("unknown", "kept") and (
                reply in OPERAND_ERRORS.get(row["op"], ()) or
                reply.startswith("DIV Q:" if row["op"] == "DIV" else row["op"] + ":")):
            self.fpga_state = "kept"
            row["verdict"], row["why"] = "info", "FPGA에 A·B 있음 (이 화면이 보낸 값은 아님)"
        else:
            row["verdict"], row["why"] = "FAIL", "예상 밖 응답"

    def watchdog(self):
        while self.alive:
            time.sleep(0.1)
            now = time.monotonic()
            with self.lock:
                while self.pending and now - self.pending[0]["sent"] > self.timeout:
                    row = self.pending.pop(0)
                    row["verdict"] = "FAIL"
                    row["lcd"] = None
                    row["why"] = "응답 없음"
                while self.early and now - self.early[0][1] > self.timeout:
                    reply = self.early.pop(0)[0]
                    self.log.append({"t": time.strftime("%H:%M:%S"), "kind": "bad",
                                     "text": "보낸 줄 없이 온 응답: " + reply})

    def set_numbers(self, a, b):
        """Give A, B to the MSPM0, which keeps them until S2 is pressed twice."""
        try:
            a, b = int(str(a).strip()), int(str(b).strip())
        except ValueError:
            return "A와 B에는 정수를 넣으세요"
        if not (-128 <= a <= 127 and -128 <= b <= 127):
            return "A와 B는 -128~127 범위입니다"
        if not self.mspm0_seen:
            self.write_mspm0("?")
        self.write_mspm0("%d,%d" % (a, b))
        return ""

    def state(self, since):
        with self.lock:
            rows = [{k: v for k, v in r.items() if k != "sent"} for r in self.rows[-200:]]
            ok = sum(1 for r in self.rows if r["verdict"] == "ok")
            bad = sum(1 for r in self.rows if r["verdict"] == "FAIL")
            start = max(0, since - self.log_base)
            return {"op": self.op, "stored": self.stored, "mspm0_restarted": self.mspm0_restarted,
                    "fpga_state": self.fpga_state, "fpga_ab": self.fpga_ab,
                    "mspm0_seen": self.mspm0_seen, "rows": rows,
                    "ok": ok, "fail": bad, "waiting": len(self.pending), "lcd_fail": self.lcd_fail,
                    "log": self.log[start:], "log_next": self.log_base + len(self.log),
                    "fake": self.fake is not None, "has_stm": self.stm is not None,
                    "ports": {"mspm0": self.mspm0_name, "stm32": self.stm_name or "연결 안 함"}}


PAGE = r"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MSPM0 계산 요청</title>
<style>
:root{--bg:#f6f7f9;--fg:#1d2330;--muted:#5d6676;--card:#fff;--line:#d9dee6;--accent:#1f6feb;--ok:#1a7f37;--bad:#cf222e;--sel:#1f6feb;--selfg:#fff}
@media (prefers-color-scheme:dark){:root{--bg:#0f1218;--fg:#e6e9ef;--muted:#9aa3b2;--card:#171b23;--line:#2b3140;--accent:#5b9cff;--ok:#3fb950;--bad:#ff6b6b;--sel:#5b9cff;--selfg:#0f1218}}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,"Malgun Gothic",sans-serif}
main{max-width:920px;margin:0 auto;padding:16px}
h1{font-size:20px;margin:4px 0 12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px;margin-bottom:12px}
.muted{color:var(--muted);font-size:13px}
.ops{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}
.op{flex:1 0 70px;text-align:center;padding:12px 0;border:2px solid var(--line);border-radius:8px;font-weight:700;letter-spacing:1px}
.op.sel{background:var(--sel);color:var(--selfg);border-color:var(--sel)}
form{display:flex;gap:10px;align-items:end;flex-wrap:wrap}
label{display:flex;flex-direction:column;font-size:13px;color:var(--muted)}
input{font-size:18px;width:110px;padding:6px 8px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}
button{font-size:15px;padding:8px 16px;border-radius:6px;border:1px solid var(--accent);background:var(--accent);color:#fff;cursor:pointer}
button.ghost{background:transparent;color:var(--accent)}
.err{color:var(--bad);min-height:1.4em}
.stored{margin-top:10px;font-size:16px}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{border-bottom:1px solid var(--line);padding:5px 6px;text-align:left;white-space:nowrap}
td.ok{color:var(--ok);font-weight:700}td.bad{color:var(--bad);font-weight:700}td.info{color:var(--accent);font-weight:700}
.gone{color:var(--bad)}
.scroll{max-height:320px;overflow:auto}
#log{font:12px/1.45 ui-monospace,Consolas,monospace;max-height:220px;overflow:auto;white-space:pre-wrap}
.k-bad{color:var(--bad)}.k-mspm0{color:var(--accent)}
</style></head><body><main>
<h1>MSPM0 계산 요청 → FPGA 계산기</h1>
<div class="card">
 <div><b>연산</b> <span class="muted">MSPM0 보드의 S2 버튼: 한 번 누르면 다음 연산(1초 뒤에 바뀜, SQR 다음은 ADD), 1초 안에 두 번 누르면 보드에 저장된 숫자와 지금 연산을 FPGA로 보냅니다. 1초 이상 누르고 있으면 FPGA에 A·B가 남아 있는지 확인합니다(숫자 없이 연산만 보냄). 이 화면에서는 연산을 바꾸거나 보낼 수 없습니다.</span></div>
 <div class="ops" id="ops">__OP_TILES__</div>
 <div class="muted" id="opnote"></div>
 <div id="fake" style="display:none"><button class="ghost" id="fakes1">S2 한 번 (가짜)</button> <button class="ghost" id="fakes2">S2 두 번 (가짜)</button> <button class="ghost" id="fakelong">S2 길게 (가짜)</button> <button class="ghost" id="fakebtn0">Zybo BTN0 (가짜)</button> <button class="ghost" id="fakereset">MSPM0 S1 reset (가짜)</button></div>
</div>
<div class="card">
 <form id="f"><label>A (-128~127)<input id="a" type="number" min="-128" max="127" step="1" placeholder="A"></label>
 <label>B (-128~127)<input id="b" type="number" min="-128" max="127" step="1" placeholder="B"></label></form>
 <div class="stored" id="stored"></div>
 <div class="stored" id="fpga"></div>
 <div class="err" id="err"></div>
 <div class="muted">숫자를 고치면 바로 MSPM0 보드에 저장됩니다. 보내기는 보드의 S2를 두 번 눌러서 합니다. 결과는 STM32 LCD에 나오고, 아래 표에서 기대값과 비교합니다.</div>
</div>
<div class="card"><div><b>결과</b> <span class="muted" id="sum"></span></div>
 <div class="scroll"><table><thead><tr><th>#</th><th>시각</th><th>보낸 숫자</th><th>연산</th><th>기대값</th><th>LCD (STM32)</th><th>판정</th></tr></thead><tbody id="rows"></tbody></table></div></div>
<div class="card"><div><b>기록</b> <span class="muted" id="ports"></span></div><div id="log"></div></div>
</main><script>
const $=id=>document.getElementById(id);let logNext=0;
const esc=s=>String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
async function post(p,b){const r=await fetch(p,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})});return r.json();}
let setTimer=null,filled=false;
async function doSet(){$('err').textContent='';const a=$('a').value,b=$('b').value;if(a===''||b==='')return;
 const r=await post('/api/set',{a:a,b:b});if(r.error)$('err').textContent=r.error;}
function queueSet(now){clearTimeout(setTimer);setTimer=setTimeout(doSet,now?0:300);}
$('a').oninput=()=>queueSet();$('b').oninput=()=>queueSet();
$('f').onsubmit=e=>{e.preventDefault();queueSet(true);};
$('fakes1').onclick=()=>post('/api/fake/s2');
$('fakes2').onclick=async()=>{await post('/api/fake/s2');await post('/api/fake/s2');};
$('fakelong').onclick=()=>post('/api/fake/s2long');
$('fakebtn0').onclick=()=>post('/api/fake/btn0');
$('fakereset').onclick=()=>post('/api/fake/s1');
const FPGA_TEXT={has:ab=>'<b>A = '+esc(ab.split(',')[0])+', B = '+esc(ab.split(',')[1])+'</b> <span class="muted">(마지막으로 보낸 값)</span>',
 kept:()=>'<b>있음</b> <span class="muted">(이 화면이 보낸 값은 아님)</span>',
 none:()=>'<b class="gone">없음 — reset으로 지워짐</b> <span class="muted">(S2 두 번으로 다시 보내면 채워집니다)</span>',
 unknown:()=>'<b>모름</b> <span class="muted">(S2를 1초 이상 누르면 확인합니다)</span>'};
async function poll(){try{const s=await (await fetch('/api/state?since='+logNext)).json();
 [...$('ops').children].forEach(d=>d.classList.toggle('sel',d.textContent===s.op));
 $('opnote').textContent=s.mspm0_seen?'':'MSPM0 응답을 기다리는 중입니다(보드 연결과 포트를 확인하세요).';
 $('fake').style.display=s.fake?'':'none';
 if(!filled&&s.mspm0_seen){filled=true;if(s.stored){const p=s.stored.split(',');$('a').value=p[0];$('b').value=p[1];}}
 const typed=$('a').value+','+$('b').value;
 $('stored').innerHTML=s.stored?('MSPM0 보드에 저장된 숫자: <b>A = '+esc(s.stored.split(',')[0])+', B = '+esc(s.stored.split(',')[1])+'</b>'+(typed!==s.stored&&$('a').value!==''&&$('b').value!==''?' <span class="muted">(화면 값과 다름 — 저장 중이거나 범위 밖)</span>':'')):'MSPM0 보드에 저장된 숫자: <b'+(s.mspm0_restarted?' class="gone"':'')+'>없음'+(s.mspm0_restarted?' — MSPM0 reset('+s.mspm0_restarted+')으로 지워짐':'')+'</b> <span class="muted">(A와 B를 넣으세요)</span>';
 $('fpga').innerHTML='FPGA 계산기에 저장된 A·B: '+FPGA_TEXT[s.fpga_state](s.fpga_ab||'')+'<div class="muted">Zybo BTN0으로 reset하면 FPGA가 A·B를 지우지만 스스로 알리지 않습니다. reset 뒤 S2를 1초 이상 누르면 이 칸이 "없음"으로 바뀝니다.</div>';
 $('ports').textContent='MSPM0 '+s.ports.mspm0+' · STM32 '+s.ports.stm32;
 $('sum').textContent=s.has_stm?('ok '+s.ok+' · FAIL '+s.fail+(s.waiting?' · 대기 '+s.waiting:'')+(s.lcd_fail?' · LCD 쓰기 실패 '+s.lcd_fail:'')):'STM32를 연결하지 않아 결과는 LCD에서 확인합니다';
 const tb=$('rows');tb.innerHTML='';for(const r of s.rows.slice().reverse()){const tr=document.createElement('tr');
  const v=r.verdict===null?'대기':r.verdict==='noLCD'?'LCD 확인':r.verdict==='ok'?'ok':r.verdict==='info'?r.why:'FAIL'+(r.why?' '+r.why:'');
  const cls=r.verdict==='ok'?'ok':r.verdict==='FAIL'?'bad':r.verdict==='info'?'info':'';
  tr.innerHTML='<td>'+r.n+'</td><td>'+r.t+'</td><td>'+esc(r.line)+'</td><td>'+r.op+'</td><td>'+esc(r.expected)+'</td><td>'+esc(r.lcd??'')+'</td><td class="'+cls+'">'+esc(v)+'</td>';tb.appendChild(tr);}
 const lg=$('log');for(const l of s.log){const d=document.createElement('div');d.className='k-'+l.kind;d.textContent=l.t+' '+({mspm0:'MSPM0> ',stm:'STM32> ',bad:'! ',info:''}[l.kind]||'')+l.text;lg.appendChild(d);}
 if(s.log.length)lg.scrollTop=1e9;logNext=s.log_next;
}catch(e){$('opnote').textContent='서버 연결 끊김: Ubuntu에서 mspm0_calc_ui.py가 실행 중인지 확인하세요';}
setTimeout(poll,300);}
poll();
</script></body></html>
"""

PAGE = PAGE.replace("__OP_TILES__", "".join(f'<div class="op">{op}</div>' for op in OPS))


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def reply(self, code, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/" or self.path.startswith("/index"):
                self.reply(200, PAGE, "text/html; charset=utf-8")
            elif self.path.startswith("/api/state"):
                m = re.search(r"since=(\d+)", self.path)
                self.reply(200, json.dumps(app.state(int(m.group(1)) if m else 0)))
            else:
                self.reply(404, json.dumps({"error": "not found"}))

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                body = {}
            if self.path == "/api/set":
                err = app.set_numbers(body.get("a", ""), body.get("b", ""))
            elif self.path.startswith("/api/fake/") and app.fake is not None and self.path[10:] in (
                    "s2", "s2long", "btn0", "s1"):
                {"s2": app.fake.press_s2, "s2long": app.fake.press_s2_long,
                 "btn0": app.fake.press_btn0, "s1": app.fake.press_s1}[self.path[10:]]()
                err = ""
            else:
                self.reply(404, json.dumps({"error": "not found"}))
                return
            self.reply(200, json.dumps({"error": err}))
    return Handler


def main():
    ap = argparse.ArgumentParser(description="PC page for the MSPM0 operation selector")
    ap.add_argument("--mspm0-port", default="auto",
                    help="XDS110 backchannel UART of the LP-MSPM0C1104 (115200 8N1); auto = by USB ID 0451:bef3")
    ap.add_argument("--stm32-port", default="auto",
                    help="Nucleo ST-LINK virtual COM (115200 8N1); auto = by USB ID, none = do not use")
    ap.add_argument("--fake", action="store_true", help="no hardware: fake MSPM0, FPGA and STM32")
    ap.add_argument("--fake-fault", choices=["rem_sign_of_b", "silent"],
                    help="with --fake: give the fake FPGA/STM32 this fault (the page must show FAIL)")
    ap.add_argument("--no-open", action="store_true", help="do not open the page on the Windows screen")
    ap.add_argument("--http-port", type=int, default=8770, help="web page port (default 8770)")
    ap.add_argument("--timeout", type=float, default=1.0, help="STM32 reply timeout in seconds (default 1.0)")
    ap.add_argument("--list-ports", action="store_true", help="list serial ports and exit")
    args = ap.parse_args()

    if args.list_ports:
        from serial.tools import list_ports
        for p in list_ports.comports():
            print("%s  %s  %s" % (p.device, p.location, p.description))
        return 0

    fake = None
    if args.fake:
        fake = FakeBoard(args.fake_fault)
        mspm0, stm = FakePort(fake, "mspm0"), FakePort(fake, "stm")
        mspm0_name, stm_name = "fake", "fake"
    else:
        import serial
        if args.mspm0_port == "auto" or args.stm32_port == "auto":
            xds, stlink = find_ports()
            if args.mspm0_port == "auto":
                if xds is None:
                    print("MSPM0_UI_FAIL XDS110 (0451:bef3) not found. Attach it: "
                          "bash /home/sean/Basic_SoC_implementation/6_SoC/8bit_SoC/scripts/wsl_usb.sh attach 0451:bef3, "
                          "or give --mspm0-port")
                    return 2
                args.mspm0_port = xds
            if args.stm32_port == "auto":
                args.stm32_port = stlink
                if stlink is None:
                    print("STM32 ST-LINK not found: running without the LCD comparison")
        if args.stm32_port == "none":
            args.stm32_port = None
        try:
            mspm0 = serial.Serial(args.mspm0_port, 115200, timeout=0.05, exclusive=True)
            stm = serial.Serial(args.stm32_port, 115200, timeout=0.05, exclusive=True) if args.stm32_port else None
        except serial.SerialException as e:
            print("MSPM0_UI_FAIL cannot open port: %s" % e)
            print("Close miniterm / the 8bit SoC calc_ui.py that use the port, and check --list-ports.")
            return 2
        mspm0_name, stm_name = args.mspm0_port, args.stm32_port
        if stm is not None:
            stm.reset_input_buffer()

    app = App(mspm0, stm, fake, args.timeout, mspm0_name, stm_name)
    threading.Thread(target=app.reader, args=(mspm0, app.on_mspm0_line), daemon=True).start()
    if stm is not None:
        threading.Thread(target=app.reader, args=(stm, app.on_stm_line), daemon=True).start()
    threading.Thread(target=app.watchdog, daemon=True).start()
    app.add_log("info", "시작: MSPM0 %s, STM32 %s" % (mspm0_name, stm_name or "연결 안 함"))
    app.write_mspm0("?")               # learn the selected operation

    server = ThreadingHTTPServer(("127.0.0.1", args.http_port), make_handler(app))
    url = "http://localhost:%d" % args.http_port
    print("MSPM0_UI_READY mspm0=%s stm32=%s page=%s (Ctrl+C to stop)" % (mspm0_name, stm_name or "none", url))
    if not args.no_open:
        how = open_window(url)
        print("page opened on the Windows screen (%s)" % how if how else
              "could not open a Windows browser; open %s yourself" % url)
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.alive = False
        server.server_close()
        mspm0.close()
        if stm is not None:
            stm.close()
        print("MSPM0_UI_STOPPED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
