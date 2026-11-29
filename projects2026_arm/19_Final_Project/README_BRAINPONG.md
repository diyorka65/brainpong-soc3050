# BRAINPONG — you vs. an untrained brain

**SOC3050 final project · Track A (Game) + station AI · Nucleo‑C031C6 in Wokwi**

Pong on the board's 128×64 OLED, with a menu, three modes, power-ups, a 3‑2‑1 countdown and jingles.
You play the left paddle. In the main mode, the right paddle belongs to a brain on the station PC
([ubrain](https://github.com/untrained-brain/ubrain)) that **starts knowing nothing**
and learns to play while the audience watches. If the brain goes quiet for 500 ms,
the board's own bot takes over: that is the failsafe, and it is what we demo as the fault.

```
 Nucleo-C031C6 (Wokwi)                                   station PC (Python)
 ┌──────────────────────────────┐   $PONG,... 10 Hz   ┌───────────────────────────────┐
 │ input 10ms  app 20ms  disp 50ms│ ─────────────────▶ │ views/l19_brainpong.py         │
 │ app.c: physics, P1, P2, draw  │                    │   └─ brainpong_agent.Agent     │
 │ shell.c: p2_frame()──app_remote│ ◀───────────────── │        ubrain.Brain (or table) │
 │ failsafe: no $P2 500ms → bot  │   $P2,<1|0|-1>     │ charts: learning curve, map    │
 └──────────────────────────────┘                    └───────────────────────────────┘
```

## What changed vs. the template

| File | Status | Owner |
|---|---|---|
| `app.c`, `app.h` | **replaced**: BrainPong (menu, modes, physics, power-ups, draw, telemetry, `app_remote`) | DK, AR, YI, OS, SM |
| `shell.c` | **+30 lines**: `p2_frame()` for `$P2`; `+`/`-` keys → `app_remote`; one line in `health` | YI |
| `sys.h` | key help text only | AR |
| `Main.c` | **+50 lines**: UP/DOWN buttons (PB6/PB7); `oled_skip_unchanged(1)`; a late display frame rests 10 ms; display and telem copy the state under `app_lock` and draw/format outside it; stacks app 256 → 160 words, display 224 → 256 (from `stats`) | AR, DK |
| `_lib/oled.c`, `_lib/oled.h` | **+30 lines**: opt-in `oled_skip_unchanged()` (16-bit hash per page, send only changed pages); off by default, other lessons unchanged | AR |
| `diagram.json` | parts in one row left of the board (so Wokwi starts zoomed in); new buttons UP (keys W and ↑) and DOWN (keys S and ↓); same wiring otherwise | AR |
| `tools/station/station.py` | **+30 lines**: a view may add keys (`keymap`, `view_key()`); nothing else changes | AR |
| `host/test_app.c` | **rewritten**: 15 tests / 44 checks (the template's health test kept) | SM |
| `host/sitl_shim.c` | new: platform stubs for the closed‑loop Python test | OS |
| `tools/station/views/l19_brainpong.py` | new station view (the brain runs here) | SM, OS |
| `tools/station/brainpong_agent.py` | new: features, ubrain wrapper, fallback learner | OS |
| `tools/station/test_brainpong.py` | new: real `app.c` vs. real agent, CHECK PASS/FAIL | OS |
| `tools/station/brainpong_fakeboard.py` | new: `app.c` behind a socket, for work without Wokwi | OS |
| `brainpong_station.bat`, `brainpong_test.bat` | new: one-click station and tests | DK |
| `health.c`, `wdog.c`, `prof.c` | **unchanged** | — |

No new peripherals. New parts: two Wokwi pushbuttons on PB6/PB7, read with the same GPIO helpers as A and B (`pin_mode`, `pin_pull`, `pin_read`).

## Run it

**Setup once:** clone `soc3050code` and `ubrain` side by side (`C:\work\soc3050code`, `C:\work\ubrain`), then run `uv sync` in `soc3050code`. Install WinLibs gcc (for the PC tests) and the Wokwi extension in **VS Code**.

```bat
cd C:\work\soc3050code\projects2026_arm\19_Final_Project
build.bat                     :: must say 0 warnings
brainpong_test.bat            :: host tests (46 checks) + brain vs. real app.c + station view; ends CHECK PASS
```

Then the live game:

1. In VS Code: **F1 → Wokwi: Start Simulator**. Wokwi must run inside VS Code, because the browser version has no serial port for the station. The OLED shows the court and `BOT` on the right.
2. Run `.\brainpong_station.bat`. It finds `..\ubrain\wheels\…cp312…win_amd64.whl` by itself (or set `UBRAIN_WHEEL`). Click the big OLED, choose **VS BRAIN** with W/S and press **Space**. Within a second the right label changes from `BOT` to `BRAIN`.
3. Type shell commands (`stats`, `health`, `quiet`, `loud`) in the **station's input box**. Do not type them in Wokwi's terminal, where they could mix with the brain's `$P2` lines.

Without ubrain, the view uses the table learner and says so on screen. `set BRAINPONG_BRAIN=ubrain|table` forces one of them; `set BRAINPONG_SAVE=brain.ubrain` keeps what it learned between runs.
Without Wokwi at all: `uv run tools\station\brainpong_fakeboard.py`, then `brainpong_station.bat --port socket://localhost:4001`.

## Modes (the board's menu)

| Mode | Right paddle | Notes |
|---|---|---|
| **VS BRAIN** | ubrain agent in the station, `$P2` at 10 Hz | learns as it plays; failsafe → board bot |
| **VS BOT** | the board's bot: EASY / NORMAL / HARD (A/D) | station stays silent; works with no PC at all |
| **2 PLAYERS** | player 2 on the same keyboard, ↑/↓ | the view turns held keys into `$P2`; failsafe → bot |

**Power-ups** appear in the middle of the court every 5–10 s and stay for 8 s. The ball takes one by flying through it:
- **W** (a box with a bar): a WIDE paddle (20 px instead of 14) for 8 s, for whoever hit the ball last.
- **S** (a box with a dot): a SLOW ball (half speed) for 8 s, for everyone.

The brain sees both effects in `$PONG` (`flags`) and adjusts.

**Also:** a 3‑2‑1 countdown before each serve, a "+1" for whoever scored, win and lose jingles, and the best rally since power‑on on the menu and game‑over screens.

## Controls

**Option 1: everything inside Wokwi.** All parts sit in one row, no taller than the board, left of it. Wokwi fits the whole diagram into its tab when the simulation starts, so a short diagram starts zoomed in.
For the largest picture, give the Wokwi tab room **before** starting: close the bottom panel (Ctrl+J) and the right side bar (Ctrl+Alt+B). Wokwi has no setting to make a part itself bigger; `+` / `-` zoom by hand, `F` fits again.
Click the diagram first: Wokwi's keys only work while it has the focus. W/S need the **English** layout (Wokwi matches the letter); the arrow keys work on any layout.

| Wokwi key | Part | Does |
|---|---|---|
| **W / S** or **↑ / ↓** (held) | green buttons UP / DOWN (PB6 / PB7, two buttons per pin) | your paddle; menu rows |
| **A** | blue button A (PB4) | start / serve now / play again |
| **B** | red button B (PB5) | pause / resume; at game over: menu |
| drag the joystick | joystick | paddle, bot level (left/right) |

**Option 2: the station window** (`brainpong_station.bat`). It shows a 7× copy of the OLED, adds the learning charts, and is the only way to get **2 PLAYERS** (↑/↓ for player 2). Click the big OLED once so it has the keyboard focus. Here any keyboard layout works.

| Station key | Board | Does |
|---|---|---|
| **W / S** | joystick up/down | your paddle; menu rows |
| **A / D** | joystick left/right | the bot's level (menu, VS BOT row) |
| **Space** | A (PB4) | start / serve now / play again |
| **P** | B (PB5) | pause / resume; at game over: back to the menu |
| P, then Space | B, then A | from pause: back to the menu |
| **↑ / ↓** | — | player 2 (2 PLAYERS) |
| `1`–`5` | knob (PA4) | ball speed at the next serve |
| `+` / `-` | — | one 120 ms push of the right paddle |

WASD, Space, P and the arrows are added by the view (`keymap` in `l19_brainpong.py`, read by `view_key()` in `station.py`). They are matched by physical key, so the Russian layout works too. Other views keep the template's keys.

## Protocol

```
board → $PONG,<ms>,<bx>,<by>,<vx Q8>,<vy Q8>,<p1y>,<p2y>,<s1>,<s2>,<rally>,<p2 mode>,<phase>,<game>,<flags>*CS   10 Hz
board → $SYS,...                                  (template, unchanged)                             1 Hz
PC    → $P2,<1|0|-1>*CS     1 = up, 0 = stay, -1 = down. Each one moves P2 for 120 ms and is the heartbeat.
```

`p2 mode`: 0 = LOCAL (board bot), 1 = REMOTE (brain or player 2). `phase`: 0 serve, 1 play, 2 pause, 3 game over, 4 menu.
`game`: 0 VS BRAIN, 1 VS BOT, 2 2 PLAYERS. `flags`: 1 P1 wide, 2 P2 wide, 4 slow ball.

## How the brain learns

The agent turns each `$PONG` into one of 18 "pictures": where the ball will be, 200 ms ahead,
relative to our paddle (9 bins), × whether the ball is coming towards us. It picks one of three actions.
It gets reward 1.0 on the next tick if that move went towards the ball, otherwise 0.0. This is the same
setup as `ubrain/examples/01_whole_brain.py`. The brain is never given the rule. It has to discover
which action each picture asks for.

Engineering details the oral will ask about:

1. **Delay.** A frame is old when it arrives, and the commands sent since are still moving the paddle (15 px each).
   Host test [7] showed that a *perfect* policy ignoring this returned only **70 %** of balls, because the paddle oscillates.
   Subtracting our own in‑flight commands (a Smith predictor) and looking the ball ahead by the delay raised it to **89 %**.
2. **The delay is measured, not assumed.** `LagMeter` checks which past command each paddle movement matches and picks the delay that fits best. In the PC tests it found 0, 100, 200 and 300 ms links correctly every time, and the brain still returned 75–100 % of balls. A fixed 100 ms guess had dropped to 50 % at 200 ms. The station prints the measured delay, which goes into the report as the Wokwi round trip.
3. **Game balance.** The ball's vertical speed is capped at 1.75 px/step (`VY_MAX`), below the remote paddle's 2.5. When it was equal, edge shots from a quick player outran the brain and its return rate fell to 72 %. The test caught this after we made the stick response quadratic.
4. **Single writer.** `app_remote()` runs in the shell task and writes only `remote_dir`, then `remote_seq`
   (two bytes, atomic on M0+). `app_step()` only reads them and keeps its own copy (`seen_seq`). So no lock is needed.

## Measured so far (host and PC; Wokwi numbers still to be taken)

| # | Requirement | Limit | Measured | How | Result |
|---|---|---|---|---|---|
| R1 | P2 failsafe after the last `$P2` | 500 ± 20 ms | 520 ms | host test [5] | PASS |
| R2 | Brain right moves (rolling 100) after 3 min of play | ≥ 90 % | 92 % at 1.5 min, 98 % at 6 min (ubrain) | `test_brainpong.py` | PASS |
| R3 | P2 return rate, trained brain, 10 Hz link, 0–200 ms delay | ≥ 75 % | ubrain 75–96 % (6 runs), table 78–100 %; at 300 ms 76 % | `test_brainpong.py`, delay sweep | PASS (borderline at the edges) |
| R4 | `$PONG` body length | ≤ 64 B (buffer 80) | 48 B | host test [9] | PASS |
| R5 | Build | 0 warnings, FLASH ≤ 70 %, RAM ≤ 87 % | 0, 68.2 %, 86.26 % | arm-none-eabi-gcc 14.2 | PASS |
| R6 | App task worst response | ≤ 2 ms | *to measure* | `stats` after 60 s in Wokwi | — |
| R7 | All stacks after full demo | ≤ 75 % | *to measure* | `stats` | — |
| R8 | OLED frames per second in Wokwi | ≥ 8 fps | *to measure* | `$SYS` OLED bytes/s ÷ 1088 | — |

## Fault demos

1. **Blind the brain:** type `quiet` (telemetry stops, so the brain sees nothing and sends nothing). Within 0.5 s the OLED shows `BOT`, you hear a low beep, and the station shows `LOCAL - failsafe`. Type `loud`, and one `$P2` brings the brain back.
2. **Bad input:** paste `$P2,7*00` into the terminal. It is dropped silently, and `health` shows `1 bad $P2 frames`.
3. **Hung task:** `hang app`. The template's watchdog resets the board. In Wokwi the fallback fires after 1.5 s with `no IWDG reset`, because Wokwi has no IWDG.

## Known limits (honest list)

- Before the fix, every frame re‑sent all 8 OLED pages (1088 B) and Wokwi measured 6.4–6.6 fps; the display task never slept, so `stats`, `$P2` and the watchdog starved (`$SYS` idle 0, feeds 0). Now only changed pages go out (335 B a frame on average in host test [8]) and a late frame rests 10 ms. The new Wokwi frame rate (~17 fps estimated) still has to be measured.
- The station view was tested with a stub canvas, driven by the real game (frames in, `$P2` out, view selection). It has not yet been tested on screen against Wokwi.
- The `.bat` launchers were written for Windows but could not be run here. If one fails, the command inside it can be run by hand.
- The first brain decision takes ~0.3 s (ubrain warms up). The board is still on its bot then, so nothing is lost.
