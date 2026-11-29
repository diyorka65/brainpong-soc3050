#!/usr/bin/env python3
"""
brainpong_fakeboard.py - BRAINPONG's real app.c, on the PC, behind a socket.

    python tools/station/brainpong_fakeboard.py          (needs gcc; listens on :4001)
    uv run tools/station/station.py --port socket://localhost:4001 --view brainpong

For working on the station view and the brain without Wokwi, and as the
backup if Wokwi is down on demo day (the rules allow a fallback only then -
say so out loud).  It is NOT the board: no RTOS, no I2C, no watchdog.  It
compiles app.c exactly as test_brainpong.py does and speaks the station
protocol: sends $PONG at 10 Hz and $SYS at 1 Hz, takes $KEY (UP, DOWN, a,
b, 1-5, + and -; arrows) and $P2.  The $SYS numbers are zeros except time.
"""
import argparse
import ctypes
import os
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brainpong_agent as ba  # noqa: E402
import test_brainpong as tb  # noqa: E402


def frame(body):
    return f"${body}*{ba.checksum(body):02X}\r\n".encode()


def valid(line):
    if not line.startswith("$") or "*" not in line:
        return None
    body, cs = line[1:].rsplit("*", 1)
    try:
        return body if int(cs[:2], 16) == ba.checksum(body) else None
    except ValueError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=4001)
    a = ap.parse_args()
    lib = tb.build()
    lib.app_init(int(time.time()) & 0xFFFF or 1)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("localhost", a.port))
    srv.listen(1)
    print(f"brainpong fakeboard on localhost:{a.port} - start the station with "
          f"--port socket://localhost:{a.port} --view brainpong")
    while True:
        conn, _ = srv.accept()
        conn.setblocking(False)
        print("station connected")
        run(lib, conn)
        print("station gone")


def run(lib, conn):
    pad = tb.Pad(knob=500, adc_ok=1)
    held = {"UP": 0, "DOWN": 0, "LEFT": 0, "RIGHT": 0}
    buf, step, t_next = b"", 0, time.monotonic()
    conn.sendall(b"BRAINPONG fakeboard (app.c on the PC, not the board)\r\n")
    while True:
        try:
            data = conn.recv(4096)
            if not data:
                return
            buf += data
        except BlockingIOError:
            pass
        except OSError:
            return
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            body = valid(raw.decode(errors="replace").strip())
            if body is None:
                continue
            f = body.split(",")
            if f[0] == "P2" and f[1] in ("1", "0", "-1"):
                lib.app_remote(int(f[1]))
            elif f[0] == "KEY" and len(f) == 3:
                k, down = f[1], f[2] == "1"
                if k in held:
                    held[k] = down
                elif down and k == "a":
                    pad.pressed |= 1
                elif down and k in ("b", "p"):
                    pad.pressed |= 2
                elif down and k in "12345":
                    pad.knob = (int(k) - 1) * 250
                elif down and k in "+=":
                    lib.app_remote(1)
                elif down and k == "-":
                    lib.app_remote(-1)
        pad.y = 100 if held["UP"] else -100 if held["DOWN"] else 0
        pad.x = 100 if held["RIGHT"] else -100 if held["LEFT"] else 0
        lib.app_step(20, ctypes.byref(pad))
        pad.pressed = 0
        step += 1
        try:
            if step % 5 == 0:
                conn.sendall(frame("PONG," + ",".join(map(str, tb.telemetry(lib)))))
            if step % 50 == 0:
                conn.sendall(frame(f"SYS,{step * 20},0,0,0,0,0"))
        except OSError:
            return
        t_next += 0.02
        time.sleep(max(0.0, t_next - time.monotonic()))


if __name__ == "__main__":
    main()
