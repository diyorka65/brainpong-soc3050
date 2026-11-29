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

Run (Wokwi running, from the repository root):
    uv run tools/station/station.py --view brainpong
Environment:
    BRAINPONG_BRAIN = auto | ubrain | table   (default auto: ubrain if installed)
    BRAINPONG_SAVE  = file.ubrain             keep what it learned between runs
Owner: [SM] Muhammadqodir Sotvoldiyev (view), [OS] Ozodbek Sobirov (agent).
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
PHASES = ("SERVE", "PLAY", "PAUSE", "GAME OVER", "MENU")
GAMES = ("VS BRAIN", "VS BOT", "2 PLAYERS")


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

    # ---- frames ------------------------------------------------------------
    def frame(self, name, f, t):
        if name == "PONG":
            self._pong(f, t)
        elif name == "SYS":
            self._sys(f, t)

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

    # ---- drawing -----------------------------------------------------------
    def draw(self):
        c, w, h = self.c, self.w, self.h
        c.delete("all")
        c.configure(bg=BG)
        if w >= 900:
            lw = int(w * 0.62)
            self._draw_game(10, 10, lw - 20, h - 20)
            self._draw_sys(lw, 10, w - lw - 10, h - 20)
        else:
            top = int(h * 0.62)
            self._draw_game(10, 10, w - 20, top - 20)
            self._draw_sys(10, top, w - 20, h - top - 10)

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
                           f"{ms / 1000:6.1f} s   failsafes {self.failsafes}" + (f"   {fx}" if fx else ""))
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
