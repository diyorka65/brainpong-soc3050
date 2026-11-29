# B2 Proposal — BRAINPONG

**Title and track:** BRAINPONG: you vs. an untrained brain. Track A (Game), with a station‑side AI opponent (two‑player play over serial).

**Team**

| ID | Name | Section | Owns |
|---|---|---|---|
| U2310143 | Komilov Diyor (lead) | 002 | game state machine and menu, ball physics and collisions, integration, report |
| U2310042 | Atxamov Rashshodbek | 002 | controls (stick, A/B, knob, WASD keymap), sound and jingles, `app_draw()` / HUD / menu screen, OLED budget |
| U2310299 | Yusufxojayev Ibrohim | 2 | P2 remote path: `$P2` in `shell.c`, `app_remote()`, failsafe, board bot and its 3 levels, fault demos |
| U2310256 | Ozodbek Sobirov | 4 | the brain: `brainpong_agent.py` (ubrain + fallback), closed‑loop test, fakeboard; power-ups in `app.c` |
| U2310259 | Muhammadqodir Sotvoldiyev | 4 | `app_telemetry()`, station view, host tests (`test_app.c`), measurements |

**One sentence:** a Pong game on the Nucleo board where the opponent is a brain on the PC that starts untrained and learns to play during the demo. If it goes silent, the board's own bot takes over within half a second.

**MVP (3 lines)**
1. The ball and both paddles run at 50 Hz in Wokwi, and the left paddle follows the joystick.
2. The board sends `$PONG` at 10 Hz, and the station answers `$P2` that moves the right paddle.
3. With no `$P2` for 500 ms, the board's bot plays the right paddle.

**Target:** a ubrain agent that learns from zero to ≥ 90 % correct moves within 3 minutes of play; a menu with three modes (VS BRAIN, VS BOT with 3 levels, 2 PLAYERS on one keyboard); scoring to 7; power‑ups (WIDE paddle, SLOW ball); 3‑2‑1 countdown, jingles, best rally; pause and serve; speed from the knob; station view with learning curve and per‑situation map; three fault demos.

**Stretch (+5):** dirty‑page OLED updates (≤ 4 pages per frame on average); the brain saved and reloaded between runs (`BRAINPONG_SAVE`).

**Requirements**

| # | What is measured | Unit | Limit | Method |
|---|---|---|---|---|
| R1 | time from the last `$P2` to P2 = LOCAL | ms | 500 ± 20 | host test [5]; Wokwi: `quiet`, stopwatch on the recording |
| R2 | brain's correct moves, rolling 100, after 3 min of play | % | ≥ 90 | `test_brainpong.py`; station view live |
| R3 | right‑paddle return rate, trained brain | % | ≥ 75 | `test_brainpong.py`; station view counters |
| R4 | app task worst response | µs | ≤ 2000 | `stats` after ≥ 60 s |
| R5 | every task stack after the full demo | % | ≤ 75 | `stats` |
| R6 | build | warnings / FLASH % / RAM % | 0 / ≤ 70 / ≤ 87 | `build.bat` |
| R7 | OLED refresh in Wokwi | fps | ≥ 8 | `$SYS` OLED bytes/s ÷ 1088 B |

**Hardware:** the template board (Nucleo‑C031C6, SSD1306, joystick, A/B, knob, buzzer, UART) plus two pushbuttons, UP on PB6 and DOWN on PB7 (Wokwi keys W/S), so the game can be played from the keyboard inside Wokwi. The parts are regrouped so that the OLED and the controls sit together.

**Fault to demonstrate:** the station goes blind (`quiet`), and P2 falls back to the board bot within 500 ms. Also shown: a malformed `$P2` is rejected and counted, and `hang app` triggers a watchdog reset.

**Biggest risk and fallback:** the Wokwi serial round trip is long, so the brain reacts late. Mitigation already built in: the agent measures the link delay from the frames (`LagMeter`) and compensates. PC tests: 0–200 ms → 77–97 % returns, 300 ms → 74–80 %. If Wokwi is slower still: lower the ball speed with the knob, and report the measured delay. Second risk: the VS Code Wokwi extension is unavailable. Fallback: `brainpong_fakeboard.py` (the same `app.c` on the PC), declared as such.
