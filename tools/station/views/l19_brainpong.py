"""
l19_brainpong.py - BRAINPONG's station view: the right paddle's brain lives HERE.

    $PONG,<ms>,<bx>,<by>,<vx Q8>,<vy Q8>,<p1y>,<p2y>,<s1>,<s2>,<rally>,<p2 mode>,<phase>,<game>,<flags>   10 Hz
    $SYS,<ms>,<idle per mille>,<switches>,<i2c errors>,<oled bytes>,<feeds>                1 Hz

Who sends $P2,<1|0|-1>*CS (shell.c: p2_frame() -> app_remote()) depends on
the mode chosen in the board's menu (<game>):
    VS BRAIN    every $PONG goes to brainpong_agent.Agent; its answer goes back
    2 PLAYERS   player 2's UP/DOWN arrows, held, are sent at 10 Hz
    VS BOT      nothing - the board's bot plays
That stream is also the board's proof that the station is alive: no $P2 for
500 ms and the board's own bot takes the paddle (OLED: BRAIN -> BOT).

Left:  the court at the board's pixels, the brain's learning curve, and its
       "picture map" - how often it is right in each of its 18 situations.
Right: the template's health pane ($SYS), unchanged.
Top:   the board's OLED mirror ($FB, ~14 fps: Wokwi's I2C is ~100 kHz).  With
       "smooth court" ticked, during play the station draws the paddles and the
       ball itself at 60 fps, predicted from the last $PONG (position + velocity,
       wall and paddle bounces) - the board's own OLED is unchanged.

Run (Wokwi running, from the repository root):
    uv run tools/station/station.py --view brainpong
Environment:
    BRAINPONG_BRAIN = auto | ubrain | table   (default auto: ubrain if installed)
    BRAINPONG_SAVE  = file.ubrain             keep what it learned between runs
Owner: [OS] Ozodbek Sobirov (view and agent).
"""

import os
import sys
import time

from .base import BG, COLOURS, DIM, FG, FONT, FONT_BIG, GRID, Strip, num
# The MODULE, not the class: views/__init__.py registers every View class it
# finds in a module's namespace.  Importing Final here would register "final"
# before "brainpong", and then the first $SYS would select the template's
# view - which never runs the brain.  (Found in review; see test_brainpong [5].)
from . import l19_final as _final

BAD, GOOD, FONT_HUGE = _final.BAD, _final.GOOD, _final.FONT_HUGE

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import brainpong_agent as ba  # noqa: E402

OLED_W, OLED_H = 128, 64
OLED_ON, OLED_OFF = "#9fe8ff", "#05080b"   # as station.py draws the mirror
PHASES = ("SERVE", "PLAY", "PAUSE", "GAME OVER", "MENU")
GAMES = ("VS BRAIN", "VS BOT", "2 PLAYERS")


class CourtPredictor:
    """The court as it was DELAY seconds ago, at any instant: smooth by design.

    $PONG frames come 10 times a second, and over Wokwi's serial link they come
    unevenly.  Drawing the newest frame (or guessing ahead of it) makes the
    paddles stop, jump and step back.  Instead, like a video player or an online
    game, we play the frames back slightly behind real time: every frame carries
    the board's own clock (<ms>), so the station keeps a short buffer and draws
    the moment DELAY ago, between the two frames around it:
      - paddles: a straight line between the two frames' positions;
      - ball: the board's rules from the earlier frame (velocity in Q8 px per
        20 ms step, SLOW halves it, bounces off the top and bottom rows), with
        what the later frame shows blended in, so a paddle hit stays smooth.
    Pure Python, no Tk: test_brainpong [6] checks it against the real app.c."""

    STEP_S = 0.020                       # app task period
    DELAY = 0.15                         # play back this far behind (frame gap + jitter)
    MAX_AHEAD = 0.15                     # if frames stop, guess at most this far
    Y_MIN, Y_MAX = ba.PONG_TOP, ba.PONG_BOTTOM + 1 - ba.BALL
    KEY_V = 2.5 / 0.020                  # px/s, a paddle's top speed (P1_MAX_V)
    SNAP_PX = 20.0                       # farther apart than this: a serve or a goal

    def __init__(self):
        self.frames = []                 # (board s, $PONG integers), oldest first
        self.lat = []                    # arrival - board time, for the clock offset
        self.v = None                    # the newest frame
        self.arrived = 0.0               # when the newest frame arrived (our clock)
        self.pb = None                   # the board time we are drawing now
        self.last_now = None

    def feed(self, v, t):
        bs = v[0] / 1000.0
        if self.frames and bs <= self.frames[-1][0]:
            if bs < self.frames[-1][0] - 1.0:          # the board restarted
                self.frames, self.lat, self.arrivals = [], [], []
            else:
                return                                  # a repeat: nothing new
        self.frames.append((bs, v))
        self.frames = self.frames[-12:]
        self.lat.append(t - bs)
        self.lat = self.lat[-20:]
        self.v, self.arrived = v, t
        self.arrivals = (getattr(self, "arrivals", []) + [(bs, t)])[-20:]
        (b0, t0), (b1, t1) = self.arrivals[0], self.arrivals[-1]
        if t1 - t0 > 0.5:                              # board seconds per our second
            self.rate = min(1.5, max(0.3, (b1 - b0) / (t1 - t0)))

    @staticmethod
    def _reflect(x, lo, hi):
        span = hi - lo
        if span <= 0:
            return lo
        x -= lo
        period = 2 * span
        x %= period
        return lo + (period - x if x > span else x)

    def _ball(self, v, dt):
        """Where frame v's ball is dt seconds later, by the board's rules."""
        flags = v[13] if len(v) > 13 else 0
        k = 0.5 if flags & ba.FL_SLOW else 1.0
        steps = dt / self.STEP_S
        x = v[1] + v[3] / 256.0 * k * steps
        y = self._reflect(v[2] + v[4] / 256.0 * k * steps, self.Y_MIN, self.Y_MAX)
        return x, y

    def at(self, now, held=0):
        """(ball x, ball y, p1 top, p2 top) in OLED pixels, as floats."""
        if not self.frames:
            return None
        # An elastic clock, as a video player's: it runs at 1x, a little faster
        # when it falls behind the newest frame, a little slower when it gets
        # ahead.  Wokwi does not always run at 100 % speed (a busy PC slows
        # it), and a fixed clock then ran out of frames, stopped, and jumped.
        r = getattr(self, "rate", 1.0)                 # Wokwi's speed, measured
        target = self.frames[-1][0] + (now - self.arrived) * r - self.DELAY
        if self.pb is None or self.last_now is None or abs(target - self.pb) > 0.5:
            self.pb = target
        else:
            dt = max(0.0, now - self.last_now)
            err = target - (self.pb + dt * r)
            self.pb += dt * r * (1.0 + max(-0.3, min(0.3, 1.0 * err / max(r, 0.3))))
        self.last_now = now
        rb = self.pb                                   # the board time to draw
        fr = self.frames
        if rb >= fr[-1][0]:                            # no newer frame yet: guess a little
            bs, v = fr[-1]
            x, y = self._ball(v, min(rb - bs, self.MAX_AHEAD))
            return [min(max(x, -ba.BALL), 128.0), y, float(v[5]), float(v[6])]
        if rb <= fr[0][0]:
            v = fr[0][1]
            return [float(v[1]), float(v[2]), float(v[5]), float(v[6])]
        i = next(j for j in range(1, len(fr)) if fr[j][0] > rb)
        (ba_, a), (bb, b) = fr[i - 1], fr[i]
        f = (rb - ba_) / (bb - ba_)
        p1 = a[5] + (b[5] - a[5]) * f
        p2 = a[6] + (b[6] - a[6]) * f
        if abs(b[1] - a[1]) > 64 or a[7] != b[7] or a[8] != b[8]:   # a goal / new serve
            src = a if f < 0.5 else b
            return [float(src[1]), float(src[2]), p1, p2]
        x, y = self._ball(a, rb - ba_)
        ex, ey = self._ball(a, bb - ba_)               # where the rules say at frame b
        x += (b[1] - ex) * f                           # ...and what b shows: blend in
        y += (b[2] - ey) * f
        return [min(max(x, -ba.BALL), 128.0), min(max(y, self.Y_MIN), self.Y_MAX), p1, p2]


class BrainPong(_final.Final):
    name = "brainpong"
    title = "BrainPong - you vs. an untrained brain (lesson 19 project)"
    frames = ("PONG", "SYS")
    help = ("click the big OLED, then: W/S = your paddle (and the menu), A/D = bot level, "
            "SPACE = start / serve / again, P = pause (+SPACE = menu), 1-5 = ball speed, "
            "UP/DOWN = player 2;  shell box: stats, health, quiet (= blind the brain -> failsafe), loud")
    # Physical keys -> station keys (station.py: view_key).  Any layout works.
    # P2UP / P2DN are not board keys (the board ignores them): this view reads
    # them from station.held and turns them into $P2 frames in 2 PLAYERS.
    keymap = {"w": "UP", "s": "DOWN", "a": "LEFT", "d": "RIGHT", "space": "a", "p": "b", "b": "b",
              "up": "P2UP", "down": "P2DN"}

    def __init__(self, canvas, station):
        super().__init__(canvas, station)
        self.agent = None                     # made on the first $PONG: ubrain loads slowly
        self.pong = None                      # the 12 integers of the last frame
        self.pong_t = None
        self.sent = 0
        self.curve = Strip(["right %"], span=300, lo=0, hi=100)
        self.hits = self.misses = 0           # P2 returns / P2 misses, seen in the frames
        self.failsafes = 0                    # REMOTE -> LOCAL transitions seen
        self.court = CourtPredictor()         # the 60 fps court (smooth mode)
        self.smooth_active = False
        self.smooth_items = None
        self.fps_n, self.fps_t, self.fps = 0, time.perf_counter(), 0.0
        self.disp = None                      # paddles as shown: they glide, never jump
        self._last_tick = time.perf_counter()
        root = getattr(station, "root", None)
        if root is not None:                  # the real window (tests use a stub)
            if sys.platform == "win32":       # Windows wakes timers every 15.6 ms by default:
                try:                          # after(16) then really waits 31 ms (~30 fps)
                    import ctypes
                    ctypes.windll.winmm.timeBeginPeriod(1)
                except Exception:             # noqa: BLE001
                    pass
            self._next_tick = time.perf_counter()
            root.after(16, self._smooth_tick)

    # ---- frames ------------------------------------------------------------
    def frame(self, name, f, t):
        if name == "PONG":
            self._pong(f, t)
        elif name == "SYS":
            self._sys(f, t)
            self._sys_new = True

    def _pong(self, f, t):
        v = [num(x) for x in f[:14]]
        if len(v) < 12 or any(not isinstance(x, int) for x in v):
            self.bad += 1
            return
        if len(v) < 14:
            v += [ba.GM_BRAIN, 0][len(v) - 12:]         # an older firmware: VS BRAIN
        game = v[12]
        if game == ba.GM_BRAIN and self.agent is None:
            self.agent = ba.Agent(prefer=os.environ.get("BRAINPONG_BRAIN", "auto"),
                                  path=os.environ.get("BRAINPONG_SAVE"), log=print)
            if self.agent.note:
                print(self.agent.note)
        p = self.pong
        if p is not None and v[0] >= p[0] and game == ba.GM_BRAIN:
            if p[3] > 0 and v[3] < 0 and v[1] > 100:
                self.hits += 1                        # vx flipped at the right edge
            if v[7] > p[7]:
                self.misses += 1                      # you scored: the brain missed
            if p[10] == 1 and v[10] == 0 and v[11] != ba.PH_MENU:
                self.failsafes += 1
        self.pong, self.pong_t = v, t
        self.court.feed(v, time.perf_counter())   # high-resolution clock (monotonic is 15.6 ms on Windows)

        if game == ba.GM_BRAIN:
            cmd = self.agent.step(v)                  # learn + decide, ~3 ms
        elif game == ba.GM_TWO:
            held = getattr(self.station, "held", {})
            cmd = (1 if "P2UP" in held else 0) - (1 if "P2DN" in held else 0)
        else:
            return                                    # VS BOT: the board plays alone
        try:
            self.station.send_line(ba.p2_frame(cmd))
            self.sent += 1
        except Exception as e:                        # link down: the board's bot plays
            print(f"brainpong: could not send $P2 ({e})")
        if game == ba.GM_BRAIN and self.agent.ticks and self.agent.ticks % 10 == 0:
            self.curve.add(t, **{"right %": 100 * self.agent.rate()})


    # ---- the 60 fps court (station side) -----------------------------------
    def _smooth_wanted(self):
        st, v = self.station, self.pong
        var = getattr(st, "smooth", None)
        on = var.get() if var is not None else False
        if not (on and v is not None and time.monotonic() - self.pong_t < 0.35):
            return None
        if v[11] == ba.PH_PLAY:
            return "play"                       # paddles and ball drawn here
        if v[11] in (ba.PH_SERVE, ba.PH_PAUSE, ba.PH_OVER):
            return "paddles"                    # the board's text stays; paddles drawn here
        return None                             # the menu: the plain mirror

    def _clean_fb(self, fb):
        """Smooth: the mirror without the board's paddles and ball (the station
        draws those itself, see _smooth_tick)."""
        if self.smooth_active:
            fb = [bytearray(p) for p in fb]
            top = ba.PONG_TOP                           # first row below the score line
            def lit(x, y):
                return fb[y >> 3][x] >> (y & 7) & 1
            def clear(x, y):
                fb[y >> 3][x] &= ~(1 << (y & 7)) & 0xFF
            for y in range(top, 64):
                for x in (2, 3, 124, 125):
                    clear(x, y)
            if self.smooth_active == "play":
                # Remove the board's ball: any small lone blob in the court.
                # The mirror updates page by page, so the ball is often half
                # drawn (a 2x1 or 1x2 dash) - a 2x2 test missed those and left
                # a ghost ball.  The net (column 63) and the power-up box
                # (5x5, bigger) are kept.
                lit_px = {(x, y) for y in range(top, 64) for x in range(128)
                          if x != OLED_W // 2 - 1 and lit(x, y)}
                seen = set()
                for p0 in lit_px:
                    if p0 in seen:
                        continue
                    blob, todo = [], [p0]
                    seen.add(p0)
                    while todo:
                        x, y = todo.pop()
                        blob.append((x, y))
                        for dx in (-1, 0, 1):
                            for dy in (-1, 0, 1):
                                q = (x + dx, y + dy)
                                if q in lit_px and q not in seen:
                                    seen.add(q)
                                    todo.append(q)
                    xs, ys = [q[0] for q in blob], [q[1] for q in blob]
                    if len(blob) <= 4 and max(xs) - min(xs) <= 1 and max(ys) - min(ys) <= 1:
                        inside_item = any(lit(x, y) for x in range(max(0, min(xs) - 2), min(128, max(xs) + 3))
                                          for y in (max(top, min(ys) - 2), min(63, max(ys) + 2))
                                          if (x, y) not in blob) and len(blob) == 1
                        if not inside_item:                 # the box's "." stays
                            for x, y in blob:
                                clear(x, y)
        return fb

    def oled_rows(self, fb):
        """The mirror as Tk PhotoImage data (station._redraw, when not smooth)."""
        fb = self._clean_fb(fb)
        on, off = OLED_ON, OLED_OFF
        out = []
        for y in range(64):
            page, bit = fb[y >> 3], 1 << (y & 7)
            out.append("{" + " ".join(on if page[x] & bit else off for x in range(128)) + "}")
        return " ".join(out)

    def oled_render(self, fb):
        """station._redraw asks this first.  Smooth: draw the mirror as runs of
        lit pixels (canvas rectangles) and hide the big zoomed image.  Tk
        redraws everything under one box that covers every change, and with
        the ball in the middle and the paddles at the edges that box was the
        whole 896 x 448 image, re-painted every frame (~40 fps on Windows).
        Rectangles are cheap to repaint.  Returns False: draw the image as usual."""
        st = self.station
        cv = getattr(st, "oled_canvas", None)
        if cv is None:
            return False
        if not self.smooth_active:
            if getattr(self, "_runs_key", None) is not None:
                cv.delete("mirror")
                if getattr(self, "_hud_item", None) is not None:
                    cv.itemconfigure(self._hud_item, state="hidden")
                cv.itemconfigure(st.oled_item, state="normal")
                self._runs_key = self._court_key = self._hud_data = None
                st._oled_last = None                     # repaint the image now
            return False
        t0 = time.perf_counter()
        clean = self._clean_fb(fb)
        self._perf("mirror", t0)
        key = (bytes(b"".join(bytes(p) for p in clean)), st.oled_scale, cv)
        if key == getattr(self, "_runs_key", None):
            return True
        self._runs_key = key
        cv.itemconfigure(st.oled_item, state="hidden")
        s, o, top = st.oled_scale, 3, ba.PONG_TOP
        # The score line changes on every hit (the rally counter): as canvas
        # rectangles that meant ~500 deleted and re-made right at the paddle,
        # a visible hitch.  So the top rows are a small picture (cheap to
        # update), and only the court below is rectangles, re-made only when
        # the court itself changes (a power-up box appears or goes).
        hud = " ".join("{" + " ".join(OLED_ON if clean[y >> 3][x] & (1 << (y & 7)) else OLED_OFF
                                      for x in range(128)) + "}" for y in range(top))
        if hud != getattr(self, "_hud_data", None) or getattr(self, "_hud_cv", None) is not cv:
            import tkinter as tk
            if getattr(self, "_hud_cv", None) is not cv:
                self._hud_img = tk.PhotoImage(master=cv, width=128, height=top)
                self._hud_cv = cv
                self._hud_item = None
            self._hud_data = hud
            self._hud_img.put(hud, to=(0, 0))
            self._hud_big = self._hud_img.zoom(s)
            if self._hud_item is None:
                self._hud_item = cv.create_image(o, o, image=self._hud_big, anchor="nw", tags="hud")
            else:
                cv.itemconfigure(self._hud_item, image=self._hud_big, state="normal")
        court_key = (bytes(b"".join(bytes(clean[y >> 3][x] >> (y & 7) & 1 for x in range(128))
                                    for y in range(top, 64))), s)
        if court_key != getattr(self, "_court_key", None):
            self._court_key = court_key
            cv.delete("mirror")
            for y in range(top, 64):
                page, bit = clean[y >> 3], 1 << (y & 7)
                x = 0
                while x < 128:
                    if page[x] & bit:
                        x0 = x
                        while x < 128 and page[x] & bit:
                            x += 1
                        cv.create_rectangle(o + x0 * s, o + y * s, o + x * s, o + (y + 1) * s,
                                            fill=OLED_ON, outline="", tags="mirror")
                    else:
                        x += 1
        if self.smooth_items is not None and self.smooth_items[0] == cv:
            for it in self.smooth_items[1]:
                cv.tag_raise(it)
        return True

    def _smooth_tick(self):
        st = self.station
        if getattr(st, "view", self) is not self:
            return                                       # another view took over
        now = time.perf_counter()
        dt, self._last_tick = min(now - self._last_tick, 0.1), now
        try:
            want = self._smooth_wanted()
            if want != self.smooth_active:
                self.smooth_active = want
                st.oled.dirty = True                     # re-render the mirror
            cv, scale = st.oled_canvas, st.oled_scale
            if self.smooth_items is None or self.smooth_items[0] != cv:
                items = [cv.create_rectangle(0, 0, 0, 0, fill=OLED_ON, outline="", state="hidden")
                         for _ in range(3)]
                for it in items:                         # above the mirror image, once
                    cv.tag_raise(it)
                self.smooth_items = (cv, items)
            cv, items = self.smooth_items
            if want:
                held = getattr(st, "held", {})
                d = (-1 if "UP" in held else 0) + (1 if "DOWN" in held else 0)
                x, y, p1, p2 = self.court.at(now, held=d)
                v = self.pong
                o = 3                                    # the image sits at (3, 3)
                def R(item, px, py, pw, ph):
                    cv.coords(item, o + px * scale, o + py * scale,
                              o + (px + pw) * scale, o + (py + ph) * scale)
                    if cv.itemcget(item, "state") != "normal":
                        cv.itemconfigure(item, state="normal")
                R(items[0], 2, p1, 2, ba.p1_height(v))
                R(items[1], 124, p2, 2, ba.p2_height(v))
                if want == "play":
                    R(items[2], x, y, ba.BALL, ba.BALL)
                else:
                    cv.itemconfigure(items[2], state="hidden")
                self.fps_n += 1
            else:
                for it in items:
                    if cv.itemcget(it, "state") != "hidden":
                        cv.itemconfigure(it, state="hidden")
            gap = self.__dict__.setdefault("_gap", [0.0])
            gap[0] = max(gap[0], dt)
            if now - self.fps_t >= 1.0:
                self.fps, self.fps_n, self.fps_t = self.fps_n / (now - self.fps_t), 0, now
            if want and now - getattr(self, "_perf_t", 0.0) >= 5.0:
                self._perf_t = now
                p = self.__dict__.get("_perf_d", {})
                print("brainpong timing: court %.0f fps, longest gap %.0f ms; " % (self.fps, gap[0] * 1000)
                      + "; ".join(f"{k} {tot / n:.1f} ms avg {mx:.0f} max x{n}" for k, (n, tot, mx) in sorted(p.items())),
                      flush=True)
                self._perf_d, gap[0] = {}, 0.0
        except Exception as e:                           # noqa: BLE001 - never kill the window
            print(f"brainpong: smooth court error: {e}")
        self._next_tick += 1 / 60
        if self._next_tick < now:
            self._next_tick = now + 1 / 60
        st.root.after(max(1, round((self._next_tick - time.perf_counter()) * 1000)), self._smooth_tick)

    # ---- drawing -----------------------------------------------------------
    def draw(self):
        # The panel is slow to draw (hundreds of canvas items) and every
        # millisecond spent here is taken from the 60 fps court above it.  So:
        # the game half (score, curve, map) at most 4 times a second, the
        # health half only when a $SYS arrives (1 Hz) or a second has passed.
        now = time.monotonic()
        c, w, h = self.c, self.w, self.h
        key = (w, h)
        full = key != getattr(self, "_drawn_key", None)
        if full:
            self._drawn_key = key
            c.delete("all")
            c.configure(bg=BG)
        if w >= 900:
            lw = int(w * 0.62)
            game, sys_ = (10, 10, lw - 20, h - 20), (lw, 10, w - lw - 10, h - 20)
        else:
            top = int(h * 0.62)
            game, sys_ = (10, 10, w - 20, top - 20), (10, top, w - 20, h - top - 10)
        # While the court is smooth, the game half only once a second, and never
        # in the same call as the health half: each costs tens of ms on Windows.
        every = 1.0 if self.smooth_active else 0.25
        did_sys = False
        if full or getattr(self, "_sys_new", False) or now - getattr(self, "_sys_t", 0.0) >= 1.0:
            self._sys_t, self._sys_new = now, False
            t0 = time.perf_counter()
            self._tagged("sys", lambda: self._draw_sys(*sys_))
            self._perf("sys", t0)
            did_sys = True
        if full or (not did_sys and now - getattr(self, "_game_t", 0.0) >= every):
            self._game_t = now
            t0 = time.perf_counter()
            self._tagged("game", lambda: self._draw_game(*game))
            self._perf("game", t0)

    def _perf(self, what, t0):
        """Timing, printed to the terminal every 5 s: where the frames go."""
        ms = (time.perf_counter() - t0) * 1000
        p = self.__dict__.setdefault("_perf_d", {})
        n, tot, mx = p.get(what, (0, 0.0, 0.0))
        p[what] = (n + 1, tot + ms, max(mx, ms))

    def _tagged(self, tag, draw):
        """Redraw one half: delete its items, draw, tag what was drawn."""
        c = self.c
        c.delete(tag)
        before = set(c.find_all() or ())
        draw()
        for item in set(c.find_all() or ()) - before:
            c.addtag_withtag(tag, item)

    def _draw_game(self, x0, y0, w, h):
        c, v = self.c, self.pong
        if v is None:
            c.create_text(x0 + w / 2, y0 + h / 2, fill=DIM, font=FONT_BIG,
                          text="waiting for $PONG ...  (quiet?  type loud)")
            return
        ms, bx, by, vx, vy, p1y, p2y, s1, s2, rally, mode, phase, game, flags = v
        kind = self.agent.kind if self.agent else "-"
        if game == ba.GM_BOT:
            right, colour, state = "BOT", FG, "P2: the board's bot"
        elif game == ba.GM_TWO:
            right, colour = ("P2", GOOD) if mode else ("BOT", BAD)
            state = "P2: player 2 (UP/DOWN)" if mode else "P2: LOCAL - failsafe"
        else:
            right, colour = ("BRAIN", GOOD) if mode else ("BOT", BAD)
            state = f"P2: REMOTE ({kind})" if mode else "P2: LOCAL - failsafe"
        c.create_text(x0, y0, anchor="nw", fill=FG, font=FONT_HUGE,
                      text=f"{'P1' if game == ba.GM_TWO else 'YOU'} {s1} : {s2} {right}")
        c.create_text(x0 + w, y0 + 4, anchor="ne", fill=colour, font=FONT_BIG, text=state)
        fx = "  ".join(n for b, n in ((1, "P1 WIDE"), (2, "P2 WIDE"), (4, "SLOW")) if flags & b)
        c.create_text(x0 + w, y0 + 28, anchor="ne", fill=DIM, font=FONT,
                      text=f"{GAMES[game] if 0 <= game < 3 else game}   "
                           f"{PHASES[phase] if 0 <= phase < 5 else phase}   rally {rally}   "
                           f"{ms / 1000:6.1f} s   failsafes {self.failsafes}" + (f"   {fx}" if fx else "")
                           + (f"   court {self.fps:.0f} fps" if self.smooth_active else ""))
        if time.monotonic() - self.pong_t > 1.0:
            c.create_text(x0 + w, y0 + 44, anchor="ne", fill=BAD, font=FONT,
                          text=f"no $PONG for {self._age(self.pong_t)} - the brain is blind")

        # the court at the board's pixels
        top = y0 + 64
        s = max(min(w / OLED_W, (h * 0.45) / OLED_H), 0.5)
        ox, oy = x0 + (w - OLED_W * s) / 2, top

        def P(px, py):
            return ox + px * s, oy + py * s

        c.create_rectangle(*P(0, 0), *P(OLED_W, OLED_H), outline=GRID, fill="#05080b")
        c.create_line(*P(0, ba.PONG_TOP - 1), *P(OLED_W, ba.PONG_TOP - 1), fill=DIM)
        c.create_line(*P(63, ba.PONG_TOP), *P(63, OLED_H), fill=GRID, dash=(4, 4))
        c.create_rectangle(*P(2, p1y), *P(4, p1y + ba.p1_height(v)), fill=COLOURS[0], outline="")
        c.create_rectangle(*P(124, p2y), *P(126, p2y + ba.p2_height(v)),
                           fill=COLOURS[3] if mode or game == ba.GM_BOT else BAD, outline="")
        if phase not in (3, 4):
            c.create_rectangle(*P(bx, by), *P(bx + 2, by + 2), fill=FG, outline="")
        if game == ba.GM_BRAIN and self.agent and self.agent.aim is not None:  # its aim
            aim = self.agent.aim
            c.create_line(*P(118, aim), *P(128, aim), fill=COLOURS[5], width=2)

        # learning: curve on the left, picture map on the right
        gy = oy + OLED_H * s + 14
        gh = y0 + h - gy
        if gh < 60:
            return
        if self.agent is None:
            c.create_text(x0, gy, anchor="nw", fill=DIM, font=FONT,
                          text="the brain wakes up when you choose VS BRAIN in the board's menu")
            return
        tot = self.hits + self.misses
        c.create_text(x0, gy, anchor="nw", fill=FG, font=FONT,
                      text=f"brain: {kind}   decisions {self.agent.ticks}   right {100 * self.agent.rate():.0f} %"
                           f"   link delay ~{self.agent.lag.lag * 100} ms"
                           f"   returns {self.hits}/{tot}" + (f" ({100 * self.hits // tot} %)" if tot else ""))
        if self.agent.note:
            c.create_text(x0, gy + 16, anchor="nw", fill=BAD, font=FONT, text=self.agent.note[:110])
        cw = int(w * 0.55)
        self.curve.draw(c, x0, gy + 34, cw - 10, gh - 34, "right moves, rolling 100")
        self._draw_map(x0 + cw, gy + 34, w - cw, gh - 34)

    def _draw_map(self, x0, y0, w, h):
        """18 cells: 9 error bins x (ball coming / going).  Colour = how often right."""
        c = self.c
        c.create_text(x0, y0, anchor="nw", fill=FG, font=FONT, text="what it learned, per picture")
        nb = len(ba.EDGES) + 1
        cw, ch = w / nb, min((h - 40) / 2, 40)
        labels = ["far up", "up", "up", "a bit", "here", "a bit", "down", "down", "far dn"]
        for row, name in enumerate(("going", "coming")):
            for b in range(nb):
                ok, n = self.agent.per_picture[b + nb * row]
                frac = ok / n if n else None
                col = GRID if frac is None else BAD if frac < 0.5 else "#e6c07b" if frac < 0.85 else GOOD
                x, y = x0 + b * cw, y0 + 18 + row * (ch + 4)
                c.create_rectangle(x + 1, y, x + cw - 1, y + ch, fill=col, outline="")
                if n:
                    c.create_text(x + cw / 2, y + ch / 2, fill=BG, font=FONT, text=f"{100 * frac:.0f}")
            c.create_text(x0 - 4, y0 + 18 + row * (ch + 4) + ch / 2, anchor="e", fill=DIM, font=FONT, text=name)
        for b in range(nb):
            c.create_text(x0 + b * cw + cw / 2, y0 + 22 + 2 * (ch + 4), anchor="n", fill=DIM,
                          font=FONT, text=labels[b])
        c.create_text(x0, y0 + 40 + 2 * (ch + 4), anchor="nw", fill=DIM, font=FONT,
                      text="where the ball will be (200 ms ahead) vs. the paddle;  green = right > 85 %")
