#!/usr/bin/env python3
"""
test_brainpong.py - closed loop on the PC: the REAL app.c vs the REAL agent.

    python tools/station/test_brainpong.py            (needs gcc on PATH)
    python tools/station/test_brainpong.py --minutes 3 --quick

It compiles projects2026_arm/19_Final_Project/app.c, _lib/oled.c and
host/sitl_shim.c into a shared library, then plays: player 1 is a decent
autopilot, player 2 is brainpong_agent.Agent, fed one $PONG frame every
100 ms that is already 100 ms old - what the station sees through Wokwi.

Checks (CHECK PASS / CHECK FAIL, exit 1 on any FAIL - like ubrain's examples):
  [1] $P2 frames: format and checksum that shell.c accepts
  [2] the table learner learns: last 600 decisions >= 90 % right, a blind twin 30 points lower;
      the agent measures a 0 ms and a 300 ms link correctly and still plays
  [3] ubrain learns the same (SKIP if ubrain is not installed)
  [4] the game: P2's return rate late in the run >= 75 % and better than at the start
  [5] the station: $SYS and $PONG select the brainpong view (not the template's);
      VS BRAIN: every $PONG answered with a $P2; 2 PLAYERS: held UP -> $P2,1;
      VS BOT: silence  (a stub canvas, no window)
  [6] the 60 fps court: CourtPredictor, fed every 5th step of the real app.c
      with frames 0-40 ms late, draws the ball within 1.5 px of the board on
      >= 95 % of steps, and the paddles never jump more than 3 px a step
Owner: [OS] Ozodbek Sobirov.
"""
import argparse
import ctypes
import os
import random
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import brainpong_agent as ba  # noqa: E402

ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
PROJ = os.path.join(ROOT, "projects2026_arm", "19_Final_Project")
LIB = os.path.join(ROOT, "projects2026_arm", "_lib")

failures = 0


def check(ok, msg):
    global failures
    print(f"  {'PASS' if ok else 'FAIL'}  {msg}")
    failures += 0 if ok else 1


class Pad(ctypes.Structure):          # _lib/pad.h
    _fields_ = [("x", ctypes.c_int16), ("y", ctypes.c_int16), ("knob", ctypes.c_int16),
                ("down", ctypes.c_uint8), ("pressed", ctypes.c_uint8),
                ("released", ctypes.c_uint8), ("adc_ok", ctypes.c_uint8)]


def build():
    out = os.path.join(tempfile.mkdtemp(), "brainpong" + (".dll" if os.name == "nt" else ".so"))
    pic = [] if os.name == "nt" else ["-fPIC"]           # MinGW warns on -fPIC; -Werror
    cmd = ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-shared", *pic,
           "-I" + PROJ, "-I" + LIB, "-o", out,
           os.path.join(PROJ, "app.c"), os.path.join(LIB, "oled.c"),
           os.path.join(PROJ, "host", "sitl_shim.c")]
    subprocess.run(cmd, check=True)
    lib = ctypes.CDLL(out)
    lib.app_init.argtypes = [ctypes.c_uint32]
    lib.app_step.argtypes = [ctypes.c_uint32, ctypes.POINTER(Pad)]
    lib.app_remote.argtypes = [ctypes.c_int]
    lib.app_telemetry.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
    return lib


def telemetry(lib):
    buf = ctypes.create_string_buffer(80)
    lib.app_telemetry(buf, 80)
    f = buf.value.decode().split(",")
    assert f[0] == "PONG" and len(f) == 15, f
    return [int(x) for x in f[1:]]


def play(lib, agent, minutes, seed=1, lag=1):
    """Returns (P2 returns, P2 chances) per third of the run."""
    rnd = random.Random(seed)
    lib.app_init(seed)
    pad = Pad(knob=600, adc_ok=1)
    queue = []
    thirds = [[0, 0], [0, 0], [0, 0]]
    steps = int(minutes * 60 * 50)
    prev = telemetry(lib)
    for i in range(steps):
        if i % 5 == 0:                                   # 10 Hz
            queue.append(telemetry(lib))
            if len(queue) > lag:                         # delivered lag x 100 ms late
                lib.app_remote(agent.step(queue.pop(0)))
        f = telemetry(lib)
        # player 1: tracks the ball with a little noise and a slow hand
        _, bx, by, vx, vy, p1y = f[:6]
        want = by + 1 if vx < 0 else 37
        err = want - (p1y + ba.p1_height(f) // 2) + rnd.randint(-6, 6)
        pad.y = max(-100, min(100, -err * 12))
        pad.pressed = 0
        if f[11] in (ba.PH_OVER, ba.PH_MENU) and i % 10 == 0:
            pad.pressed = 1                              # A: start (VS BRAIN) / play again
        lib.app_step(20, ctypes.byref(pad))
        g = telemetry(lib)
        k = min(2, i * 3 // steps)
        if prev[3] > 0 and g[3] < 0 and g[1] > 100:      # vx flipped at the right: P2 hit
            thirds[k][0] += 1; thirds[k][1] += 1
        if g[7] > f[7] or (f[11] != ba.PH_OVER and g[11] == ba.PH_OVER and g[7] >= 7):
            thirds[k][1] += 1                            # P1 scored: P2 missed
        prev = g
    return thirds


def learned(agent, n=600):
    """Mean of the rolling rate over the last n decisions (sampled every 10)."""
    tail = [r for _, r in agent.history[-(n // 10):]]
    return sum(tail) / len(tail) if tail else 0.0


def judge(sees, blind, who, secs):
    s, b = learned(sees), learned(blind)
    check(s >= 0.9 and s - b >= 0.3,
          f"{who}: right moves over the last 600: sees {s:.2f} >= 0.90; blind twin {b:.2f}, "
          f"at least 0.30 below  ({secs:.1f} s)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=6)
    ap.add_argument("--quick", action="store_true", help="skip the ubrain run")
    a = ap.parse_args()

    print("[1] $P2 frames")
    f1, f0, fm = ba.p2_frame(1), ba.p2_frame(0), ba.p2_frame(-1)
    check(f1.startswith("$P2,1*") and fm.startswith("$P2,-1*") and len(f0) == 8,
          f"{f1}  {f0}  {fm}")
    check(int(fm[-2:], 16) == ba.checksum("P2,-1"), "checksum = XOR of the bytes between $ and *")

    lib = build()
    print(f"\n[2] table learner, {a.minutes:g} min of game time")
    t0 = time.time()
    tb = ba.Agent(prefer="table", log=lambda *_: None)
    thirds = play(lib, tb, a.minutes)
    blind = ba.Agent(prefer="table", blind=True, log=lambda *_: None)
    play(lib, blind, a.minutes)
    judge(tb, blind, "table", time.time() - t0)
    report(thirds, "table", tb)
    for lag in (0, 3):                                   # 0 ms and 300 ms links
        t = ba.Agent(prefer="table", log=lambda *_: None)
        th = play(lib, t, 4, lag=lag)
        h, n = th[2]
        check(t.lag.lag == lag and 100 * h // max(n, 1) >= 60,
              f"link {lag * 100} ms: LagMeter measured {t.lag.lag * 100} ms, late returns {100 * h // max(n, 1)}% >= 60%")

    print("\n[3] ubrain")
    try:
        import ubrain  # noqa: F401
        have = True
    except ImportError:
        have = False
    if a.quick or not have:
        print("  SKIP  " + ("--quick" if a.quick else "ubrain not installed:  uv add \"ubrain==0.54.0.dev1\""))
    else:
        t0 = time.time()
        ub = ba.Agent(prefer="ubrain")
        thirds = play(lib, ub, a.minutes)
        ubb = ba.Agent(prefer="ubrain", blind=True)
        play(lib, ubb, a.minutes)
        curve = "  ".join(f"{r:.2f}" for _, r in ub.history[::max(1, len(ub.history) // 8)])
        print(f"        learning curve (rolling 100): {curve}")
        check(ub.kind == "ubrain", f"the brain running is '{ub.kind}'")
        judge(ub, ubb, "ubrain", time.time() - t0)
        report(thirds, "ubrain", ub)

    print("\n[5] the station view")
    test_view(lib)

    print("\n[6] the 60 fps court")
    test_court(lib)

    print(f"\n{'CHECK PASS' if failures == 0 else 'CHECK FAIL'}  ({failures} failed)")
    return 1 if failures else 0


class _Canvas:
    """Accepts every tkinter Canvas call and draws nothing."""
    def winfo_width(self):
        return 1400

    def winfo_height(self):
        return 860

    def __getattr__(self, name):
        return lambda *a, **k: None


class _Station:
    """What a view may call on the station: send_line(), feeding app_remote(), and held keys."""
    def __init__(self, lib):
        self.lib, self.lines, self.held = lib, [], {}

    def send_line(self, text):
        self.lines.append(text)
        body = text[1:text.index("*")]
        if ba.checksum(body) == int(text[-2:], 16) and body.startswith("P2,"):
            self.lib.app_remote(int(body[3:]))
        return True

    def send_key(self, key, down):
        pass


def test_view(lib):
    try:
        import views
    except Exception as e:                                  # noqa: BLE001
        check(False, f"views package does not import: {e}")
        return
    sys_v, pong_v = views.for_frame("SYS"), views.for_frame("PONG")
    check(sys_v is not None and sys_v.name == "brainpong" and pong_v.name == "brainpong",
          f"$SYS selects '{sys_v.name if sys_v else None}', $PONG selects '{pong_v.name}' (want brainpong)")
    os.environ.setdefault("BRAINPONG_BRAIN", "table")       # fast; [3] covered ubrain
    st = _Station(lib)
    v = pong_v(_Canvas(), st)
    v.resize(1400, 860)
    lib.app_init(9)
    pad = Pad(knob=500, adc_ok=1)
    lib.app_step(20, ctypes.byref(pad))
    pad.pressed = 1                                         # menu: A = VS BRAIN
    lib.app_step(20, ctypes.byref(pad))
    pad.pressed = 0
    frames, errors = 0, 0
    for i in range(3000):                                   # 60 s
        if i % 5 == 0:
            frames += 1
            try:
                v.frame("PONG", [str(x) for x in telemetry(lib)], i * 0.02)
                v.draw()
            except Exception as e:                          # noqa: BLE001
                errors += 1
                print("        view error:", repr(e))
        if i % 50 == 0:
            v.frame("SYS", [str(i * 20), "700", str(i * 9), "0", str(i * 600), str(i // 25)], i * 0.02)
        lib.app_step(20, ctypes.byref(pad))
    v.frame("PONG", ["junk"], 61.0)
    v.draw()
    mode = telemetry(lib)[10]
    check(errors == 0 and len(st.lines) == frames and v.bad == 1,
          f"VS BRAIN: {frames} $PONG in, {len(st.lines)} $P2 out, {errors} view errors, junk frame counted ({v.bad})")
    check(mode == 1, f"the board's P2 is REMOTE while the view runs (mode {mode})")

    # 2 PLAYERS: the menu's third row, then player 2 holds UP
    lib.app_init(21)
    pad = Pad(knob=500, adc_ok=1)
    for y in (0, -100, 0, -100, 0):                         # down, down: 2 PLAYERS
        pad.y = y
        lib.app_step(20, ctypes.byref(pad))
    pad.pressed = 1
    lib.app_step(20, ctypes.byref(pad))
    pad.pressed = 0
    st.lines.clear()
    st.held = {"P2UP": 0.0}
    y0 = telemetry(lib)[6]
    for i in range(60):
        if i % 5 == 0:
            v.frame("PONG", [str(x) for x in telemetry(lib)], 70 + i * 0.02)
            v.draw()
        lib.app_step(20, ctypes.byref(pad))
    f = telemetry(lib)
    check(f[12] == 2 and st.lines and all(x.startswith("$P2,1*") for x in st.lines) and f[6] < y0 and f[10] == 1,
          f"2 PLAYERS: UP held -> {len(st.lines)} x $P2,1, P2 moved {y0} -> {f[6]} px, REMOTE")
    st.held = {}
    st.lines.clear()
    # VS BOT: the view must stay silent
    lib.app_init(22)
    for y in (0, -100, 0):
        pad.y = y
        lib.app_step(20, ctypes.byref(pad))
    pad.pressed = 1
    lib.app_step(20, ctypes.byref(pad))
    pad.pressed = 0
    for i in range(50):
        if i % 5 == 0:
            v.frame("PONG", [str(x) for x in telemetry(lib)], 80 + i * 0.02)
        lib.app_step(20, ctypes.byref(pad))
    check(telemetry(lib)[12] == 1 and not st.lines, f"VS BOT: the view sent {len(st.lines)} $P2 (want 0)")


def test_court(lib):
    try:
        from views.l19_brainpong import CourtPredictor
    except Exception as e:                                  # noqa: BLE001
        check(False, f"CourtPredictor does not import: {e}")
        return
    lib.app_init(33)                                        # menu row 2: VS BOT, both sides play
    pad = Pad(knob=500, adc_ok=1)
    for y in (0, -100, 0):
        pad.y = y
        lib.app_step(20, ctypes.byref(pad))
    pad.pressed = 1
    lib.app_step(20, ctypes.byref(pad))
    pad.pressed = 0
    cp = CourtPredictor()
    rng = random.Random(6)
    lags = []
    hist = []                                               # the board's true positions
    near = total = smooth = moves = 0
    worst = 0.0
    prev = None
    for i in range(15000):                                  # 5 min of game time
        f = telemetry(lib)
        hist.append(f)
        pad.y = 100 if (i // 150) % 2 else -100             # player 1 keeps moving
        pad.pressed = 1 if f[11] == 3 and i % 50 == 0 else 0   # game over: A = again
        t = i * 0.02
        if i % 5 == 0:
            cp.feed(f, t + rng.uniform(0.0, 0.04))          # frames arrive 0..40 ms late
        if i > 50:
            shown = cp.at(t + 0.04)
            # the board's own state at the board time being drawn (cp.pb)
            k = min(range(max(0, i - 30), i + 1), key=lambda j: abs(hist[j][0] / 1000.0 - cp.pb))
            truth = hist[k]
            lags.append(hist[i][0] / 1000.0 - cp.pb)
            if truth[11] == 1 and all(h[11] == 1 and h[7] == truth[7] and h[8] == truth[8]
                                      for h in hist[max(0, k - 3):k + 4]):
                err = max(abs(shown[0] - truth[1]), abs(shown[1] - truth[2]))
                worst = max(worst, err)
                total += 1
                near += err <= 1.5
                if prev is not None:
                    moves += 1
                    smooth += abs(shown[2] - prev[2]) <= 3.0 and abs(shown[3] - prev[3]) <= 3.0
            prev = shown if truth[11] == 1 else None
        lib.app_step(20, ctypes.byref(pad))
    pct = 100 * near / total if total else 0
    sm = 100 * smooth / moves if moves else 0
    lag_lo, lag_hi = min(lags[500:]), max(lags[500:])
    check(0.05 <= lag_lo and lag_hi <= 0.30,
          f"the picture stays {lag_lo * 1000:.0f}-{lag_hi * 1000:.0f} ms behind the board (elastic clock, never runs dry)")
    check(total > 1000 and pct >= 95 and sm >= 99,
          f"frames arriving 0-40 ms late: ball within 1.5 px of the board on {pct:.1f} % of {total} "
          f"steps (worst {worst:.1f} px); paddles never jump more than 3 px a step on {sm:.1f} %")


def report(thirds, who, agent=None):
    """Returns in the last third >= 75 %.  'It learned' is judged on the
    right-move curve (first 100 decisions vs. the end), not on returns:
    the brain learns in under a minute, so every third of a 6-minute run
    is mostly trained play, and returns also depend on player 1's shots."""
    pct = [100 * h // t if t else 0 for h, t in thirds]
    print(f"        {who}: P2 returns per third of the run: " +
          "  ".join(f"{h}/{t} ({p}%)" for (h, t), p in zip(thirds, pct)))
    first = agent.history[9][1] if agent and len(agent.history) > 9 else 0.0
    check(pct[2] >= 75 and (agent is None or learned(agent) - first >= 0.1),
          f"{who}: late return rate {pct[2]}% >= 75%; right moves rose from {first:.2f} "
          f"(first 100) to {learned(agent) if agent else 0:.2f}")


if __name__ == "__main__":
    sys.exit(main())
