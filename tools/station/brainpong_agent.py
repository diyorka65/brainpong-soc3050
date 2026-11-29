"""
brainpong_agent.py - the right paddle's brain, for BRAINPONG (lesson 19 project).

    board  --$PONG,... 10 Hz-->  station view  --features-->  Agent  --$P2,<1|0|-1>-->  board

The agent never sees pixels or the C code.  Each $PONG frame becomes ONE
small integer, its "picture" (Features.picture), and the brain has to find
out by itself which of three actions each picture calls for:

    0 = stay ($P2,0)    1 = up ($P2,1)    2 = down ($P2,-1)

Reward is the ubrain example's: 1.0 when the PREVIOUS action was the one
that moves the paddle towards where the ball will be, else 0.0.  It is paid
on the next tick, together with the next picture - exactly as in
ubrain/examples/01_whole_brain.py.

Two brains, one interface (Agent.kind tells which is running):
    "ubrain"  ubrain.Brain(variant="small") - the untrained brain
              (github.com/untrained-brain/ubrain), Python 3.11-3.13
    "table"   a 30-line action-value table, epsilon-greedy: the fallback if
              ubrain is not installed or throws, and the baseline we compare to

Why the features look ahead (team note - the oral will ask):
    A frame is old when it arrives, and the commands we sent since have been
    moving our paddle (15 px each - app.h: PONG_REMOTE_HOLD 120 ms x 2.5
    px/step).  Ignoring that made a PERFECT policy return only 70 % of balls
    in host test [7]; subtracting our own in-flight commands (a Smith
    predictor) and looking the ball ahead by the delay made it 89 %.
    The delay is not assumed: LagMeter measures it from the frames - which
    command shows up in the paddle, how many frames later.  The view prints
    it: that is our measured Wokwi round trip for the report.

Standard library only, plus ubrain/numpy if present.  Owner: [OS] Ozodbek Sobirov.
"""

from __future__ import annotations

import os
import random
from collections import deque

# ---- must match projects2026_arm/19_Final_Project/app.h --------------------
PONG_TOP, PONG_BOTTOM = 10, 63
PAD_H, BALL = 14, 2
HOLD_PX = 15                      # one command alone: 120 ms / 20 ms * 2.5 px
STEP_PX = 12.5                    # in a chain, each lasts one frame: 100 ms * 2.5 px/20 ms
STEPS_PER_FRAME = 5               # 20 ms steps per 100 ms $PONG
DEAD_PX = 3                       # |error| <= 3 px: stay is right

ACTIONS = (0, +1, -1)             # action index -> $P2 value
EDGES = (-24, -12, -6, -DEAD_PX - 1, DEAD_PX, 6, 12, 24)   # 9 error bins
N_PICTURES = (len(EDGES) + 1) * 2                          # x approaching or not

PH_SERVE, PH_PLAY, PH_PAUSE, PH_OVER, PH_MENU = 0, 1, 2, 3, 4
GM_BRAIN, GM_BOT, GM_TWO = 0, 1, 2            # $PONG field 12: the menu's choice
FL_P1_WIDE, FL_P2_WIDE, FL_SLOW = 1, 2, 4      # $PONG field 13: power-ups running
PAD_WIDE = 20


def p2_height(f) -> int:
    return PAD_WIDE if len(f) > 13 and f[13] & FL_P2_WIDE else PAD_H


def p1_height(f) -> int:
    return PAD_WIDE if len(f) > 13 and f[13] & FL_P1_WIDE else PAD_H


def checksum(body: str) -> int:
    x = 0
    for b in body.encode():
        x ^= b
    return x


def p2_frame(value: int) -> str:
    """$P2,<1|0|-1>*CS - what shell.c's p2_frame() accepts."""
    body = f"P2,{value}"
    return f"${body}*{checksum(body):02X}"


class Features:
    """One $PONG frame + what we sent -> error in px, picture, right action."""

    @staticmethod
    def error(f, inflight_px: int, lag: int = 1) -> int:
        """inflight_px: how far our commands not yet visible in f have moved
        the paddle (positive = up).  lag: frames of link delay (0..4)."""
        _, bx, by, vx, vy, p1y, p2y = f[:7]
        if len(f) > 13 and f[13] & FL_SLOW:
            vy /= 2                                   # SLOW: half the distance per step
        ahead = by + BALL // 2 + int(vy * STEPS_PER_FRAME * (lag + 1) / 256)
        for _ in range(3):                            # fold off the walls
            if ahead < PONG_TOP:
                ahead = 2 * PONG_TOP - ahead
            elif ahead > PONG_BOTTOM:
                ahead = 2 * PONG_BOTTOM - ahead
        want = ahead if vx > 0 else (PONG_TOP + PONG_BOTTOM + 1) // 2
        p2_now = p2y - inflight_px                    # Smith predictor
        return want - (p2_now + p2_height(f) // 2)    # < 0: the ball is above us

    @staticmethod
    def picture(err: int, approaching: bool) -> int:
        b = sum(err > e for e in EDGES)               # 0..8
        return b + (len(EDGES) + 1) * int(approaching)

    @staticmethod
    def right_action(err: int) -> int:
        """Index into ACTIONS: the teacher's answer, used only to pay reward."""
        return 1 if err < -DEAD_PX else 2 if err > DEAD_PX else 0


class LagMeter:
    """How many frames late does the board show our commands?  For each
    candidate lag L, score how often the paddle moved the way the command
    sent L+1 frames ago said.  The best score wins; until it is clear, 1."""

    MAX = 4

    def __init__(self):
        self.score = [0.0] * (self.MAX + 1)
        self.sent = []                                # our $P2 values, newest last
        self.prev_p2 = None
        self.lag = 1

    def observe(self, p2y: int):
        if self.prev_p2 is not None and p2y != self.prev_p2:
            moved = 1 if p2y < self.prev_p2 else -1   # up = +1
            for L in range(self.MAX + 1):
                if len(self.sent) > L:
                    c = self.sent[-(L + 1)]
                    hit = 1.0 if c == moved else -1.0 if c == -moved else 0.0
                    self.score[L] = 0.97 * self.score[L] + hit
            best = max(range(self.MAX + 1), key=lambda L: self.score[L])
            if self.score[best] > 5.0:
                self.lag = best
        self.prev_p2 = p2y

    def sent_cmd(self, cmd: int):
        self.sent.append(cmd)
        del self.sent[:-(self.MAX + 2)]

    def inflight_px(self) -> int:
        """Paddle travel of the commands the frame cannot show yet."""
        recent = self.sent[-self.lag:] if self.lag else []
        px = 0.0
        for i, c in enumerate(reversed(recent)):      # newest first
            px += c * (HOLD_PX if i == 0 else STEP_PX)
        return int(px)


class TableBrain:
    """Fallback learner: running-mean value per (picture, action), epsilon-greedy."""
    kind = "table"

    def __init__(self, seed=1):
        self.rng = random.Random(seed)
        self.q = [[0.5] * len(ACTIONS) for _ in range(N_PICTURES)]
        self.n = [[0] * len(ACTIONS) for _ in range(N_PICTURES)]
        self.prev = None
        self.ticks = 0

    def tick(self, picture: int, reward):
        if self.prev is not None and reward is not None:
            p, a = self.prev
            self.n[p][a] += 1
            self.q[p][a] += (reward - self.q[p][a]) / self.n[p][a]
        eps = max(0.05, 1.0 - self.ticks / 400)
        if self.rng.random() < eps:
            a = self.rng.randrange(len(ACTIONS))
        else:
            row = self.q[picture]
            a = max(range(len(ACTIONS)), key=lambda i: row[i])
        self.prev = (picture, a)
        self.ticks += 1
        return a

    def sleep(self):
        pass


class UBrain:
    """The untrained brain.  Same shape as 01_whole_brain.py: one sense, reward, action."""
    kind = "ubrain"

    def __init__(self, seed=1, path=None):
        import numpy as np
        from ubrain import Brain, GaussianCodes
        self.codecs = {"sense.vision": GaussianCodes(dim=64, seed=1)}
        self.path = path
        if path and os.path.exists(path):
            self.b = Brain.load(path, codecs=self.codecs)    # continues exactly
        else:
            self.b = Brain(variant="small", rng=np.random.default_rng(seed))
            self.b.attach("sense", "vision", codec=self.codecs["sense.vision"])
            self.b.attach("reward")
            self.b.attach("action", n=len(ACTIONS))
        self.ticks = 0

    def tick(self, picture: int, reward):
        a = self.b.tick({"sense.vision": picture, "reward": reward})["action"]
        self.ticks += 1
        return 0 if a is None else int(a)                    # no choice = stay

    def sleep(self):
        """Consolidate between points when the day's store is filling up."""
        if getattr(self.b, "sleep_pressure", 0.0) > 0.8:
            self.b.night()
            if self.path:
                self.b.save(self.path)


class Agent:
    """What the view talks to.  step(frame) -> $P2 value; stats for the charts."""

    def __init__(self, prefer: str = "auto", seed: int = 1, path=None, log=print, blind=False):
        self.log = log
        self.blind = blind                # test only: a twin that sees nothing useful
        self.blind_rng = random.Random(seed + 99)
        self.brain = None
        self.note = ""
        if prefer in ("auto", "ubrain"):
            try:
                self.brain = UBrain(seed=seed, path=path)
            except Exception as e:                            # not installed, wrong Python...
                self.note = f"ubrain unavailable ({type(e).__name__}: {e}) - table learner"
                if prefer == "ubrain":
                    raise
        if self.brain is None:
            self.brain = TableBrain(seed=seed)
        self.last_cmd = 0
        self.lag = LagMeter()
        self.aim = None                   # px row it is aiming for, for the view
        self.prev = None                  # (picture, action index, err) of the last tick
        self.rewards = deque(maxlen=100)  # rolling reward = % right moves
        self.history = []                 # (tick, rolling %) every 10 ticks, for the curve
        self.per_picture = [[0, 0] for _ in range(N_PICTURES)]   # [right, total]
        self.ticks = 0

    @property
    def kind(self):
        return self.brain.kind

    def rate(self) -> float:
        return sum(self.rewards) / len(self.rewards) if self.rewards else 0.0

    def step(self, f) -> int:
        """f: the integers of a $PONG frame after the name. Returns -1, 0 or +1.
        Learns only in VS BRAIN; in the menu, pause and game over it only
        answers 0 - the heartbeat."""
        phase = f[11]
        game = f[12] if len(f) > 12 else GM_BRAIN
        self.lag.observe(f[6])
        if phase not in (PH_SERVE, PH_PLAY) or game != GM_BRAIN:
            if phase == PH_OVER:
                self.brain.sleep()
            self.last_cmd = 0
            self.lag.sent_cmd(0)
            self.prev = None                          # no reward across a pause
            return 0                                  # heartbeat only, no learning
        inflight = self.lag.inflight_px()
        err = Features.error(f, inflight, self.lag.lag)
        self.aim = err + f[6] - inflight + p2_height(f) // 2   # paddle centre it wants
        pic = Features.picture(err, f[3] > 0)
        if self.blind:                                # never the same picture twice
            pic = (N_PICTURES + self.ticks if self.brain.kind == "ubrain"
                   else self.blind_rng.randrange(N_PICTURES))
        reward = None
        if self.prev is not None:
            p_pic, p_a, p_err = self.prev
            reward = float(p_a == Features.right_action(p_err))
            self.rewards.append(reward)
            if p_pic < N_PICTURES:
                self.per_picture[p_pic][0] += int(reward)
                self.per_picture[p_pic][1] += 1
        try:
            a = self.brain.tick(pic, reward)
        except Exception as e:                        # a brain must never stop the game
            self.note = f"{self.brain.kind} failed ({type(e).__name__}: {e}) - table learner"
            self.log(self.note)
            self.brain = TableBrain()
            a = self.brain.tick(pic, None)
        self.prev = (pic, a, err)
        self.last_cmd = ACTIONS[a]
        self.lag.sent_cmd(self.last_cmd)
        self.ticks += 1
        if self.ticks % 10 == 0:
            self.history.append((self.ticks, self.rate()))
        if phase == PH_SERVE:
            self.brain.sleep()                        # between points; ~ms, and only
        return self.last_cmd                          # when sleep_pressure > 0.8
