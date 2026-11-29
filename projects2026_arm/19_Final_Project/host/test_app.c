/*
 * host/test_app.c - BrainPong host tests (from the template harness).
 *
 * It compiles the project's pure-C files - app.c, health.c, and _lib/oled.c's
 * drawing code - with the PC's gcc, drives them with scripted controls and a
 * fake clock, and checks numbers.  No board, no simulator, no RTOS: a test
 * run takes milliseconds, so it can play an hour of game time, every time.
 *
 * The pattern, for your own tests:
 *   1. a fake platform:  stubs for anything the app calls OUT to
 *                        (app_sound, i2c_write_read) that record calls;
 *   2. scripted inputs:  a pad_t you fill in per step - or a "bot" that
 *                        computes one from the state, as a player would;
 *   3. CHECK(cond, ...): prints PASS/FAIL with the measured numbers;
 *   4. exit status:      non-zero if anything failed, so a script can tell.
 *
 * Build and run:  run.bat  (Windows)   or   ./run.sh  (Git Bash, Linux, macOS)
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "app.h"
#include "health.h"
#include "oled.h"
#include "i2c.h"

/* ============================================================================
 *  1. The fake platform
 * ============================================================================ */
static uint32_t sounds, sound_hz_last;
void app_sound(uint32_t hz, uint32_t ms) { (void)ms; sounds++; sound_hz_last = hz; }

/* oled.c's only hardware call.  Count the bytes so a test can see what a
 * flush would have cost on the real bus. */
static uint32_t i2c_bytes;
int i2c_write_read(uint8_t addr, const uint8_t *w, size_t wn, uint8_t *r, size_t rn)
{
    (void)addr; (void)w; (void)r; (void)rn;
    i2c_bytes += (uint32_t)wn;
    return I2C_OK;
}

/* ============================================================================
 *  3. CHECK
 * ============================================================================ */
static int failures, checks;
/* `cond` is evaluated ONCE - it may call the code under test.  (The first
 * version evaluated it twice, and a check that called health_check() failed
 * on the second call: a test harness has bugs too.) */
#define CHECK(cond, ...) do {                                         \
        int ok_ = (cond);                                             \
        checks++;                                                     \
        printf("  %s  ", ok_ ? "PASS" : "FAIL");                      \
        printf(__VA_ARGS__);                                          \
        printf("\n");                                                 \
        if (!ok_) { failures++; }                                     \
    } while (0)

/* ============================================================================
 *  2. Scripted inputs
 * ============================================================================ */
static pad_t pad_idle(void)
{
    pad_t p;
    memset(&p, 0, sizeof p);
    p.knob = 500;                       /* the diagram's default: mid-travel */
    p.adc_ok = 1;
    return p;
}

static int16_t clamp100(int32_t v) { return (int16_t)(v > 100 ? 100 : v < -100 ? -100 : v); }

static uint32_t rng = 12345u;
static uint32_t rnd(void) { rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5; return rng; }

static pad_t pad_random(void)
{
    pad_t p = pad_idle();
    p.y = (int16_t)((int32_t)(rnd() % 201u) - 100);
    p.x = (int16_t)((int32_t)(rnd() % 201u) - 100);
    p.knob = (int16_t)(rnd() % 1001u);
    if (rnd() % 50u == 0u)   { p.pressed |= PAD_A; }
    if (rnd() % 1500u == 0u) { p.pressed |= PAD_B; }
    if (rnd() % 3000u == 0u) { p.adc_ok = 0; }
    return p;
}

static void steps(uint32_t n, const pad_t *p) { for (uint32_t i = 0; i < n; i++) { app_step(APP_PERIOD_MS, p); } }

/* Power on (the menu), walk down to row `game` like a player, press A. */
static void start(uint32_t seed, int game)
{
    app_init(seed);
    pad_t p = pad_idle();
    app_step(APP_PERIOD_MS, &p);                   /* stick at rest: arm the edges */
    for (int i = 0; i < game; i++) {
        p.y = -100; app_step(APP_PERIOD_MS, &p);   /* down = next row        */
        p.y = 0;    app_step(APP_PERIOD_MS, &p);
    }
    p.pressed = PAD_A;
    app_step(APP_PERIOD_MS, &p);
}

/* Centre of a paddle / the ball, Q8. */
static int32_t ball_cy(const app_state_t *s) { return s->by + PONG_BALL * 128; }
static int32_t pad_cy(int32_t top)           { return top + PONG_PAD_H * 128; }

/* Player 1 autopilot: a P controller on the paddle, as a careful human. */
static pad_t p1_bot(const app_state_t *s)
{
    pad_t p = pad_idle();
    int32_t want = s->vx < 0 ? ball_cy(s) : (PONG_TOP + PONG_BOTTOM + 1) * 128;
    p.y = clamp100(-(want - pad_cy(s->p1y)) / 20);           /* up = +       */
    return p;
}

/* The station's brain, at its best: it sees a $PONG frame every 100 ms,
 * already 100 ms old, and answers $P2,<1|0|-1> each time (also its
 * heartbeat).  What a perfectly trained ubrain could achieve over this link -
 * the same rule tools/station/brain_agent.py uses to hand out reward.
 *
 * `last` is the command it sent before: that one has moved the paddle up to
 * 15 px since the frame was taken.  Without counting it (a Smith predictor)
 * the paddle overshoots and oscillates - this test caught exactly that: 70 %. */
static int remote_policy(int32_t by_px, int32_t vx, int32_t vy, int32_t p2y_px, int last,
                         int h, int slow)
{
    p2y_px -= last * (int32_t)(PONG_REMOTE_HOLD / APP_PERIOD_MS) * 5 / 2;   /* 15 px */
    /* Look 10 steps ahead: 100 ms the frame is old + 100 ms to the next one;
     * a SLOW ball covers half the distance. */
    int32_t ahead = by_px + PONG_BALL / 2 + vy * 10 / 256 / (slow ? 2 : 1);
    if (ahead < PONG_TOP)    { ahead = 2 * PONG_TOP - ahead; }         /* fold */
    if (ahead > PONG_BOTTOM) { ahead = 2 * PONG_BOTTOM - ahead; }
    int32_t want = vx > 0 ? ahead : (PONG_TOP + PONG_BOTTOM + 1) / 2;
    int32_t err = want - (p2y_px + h / 2);
    return err < -3 ? +1 : err > 3 ? -1 : 0;                  /* +1 = up      */
}

/* ============================================================================
 *  The tests
 * ============================================================================ */
static void test_serve(void)
{
    printf("\n[1] serve: auto after %u ms, or at once on A\n", PONG_SERVE_MS);
    start(1, GM_BRAIN);
    pad_t p = pad_idle();
    uint32_t ms = 0;
    while (app_state()->phase == PH_SERVE && ms < 5000u) { app_step(APP_PERIOD_MS, &p); ms += APP_PERIOD_MS; }
    CHECK(app_state()->phase == PH_PLAY && ms == PONG_SERVE_MS,
          "auto-serve after %lu ms (spec %u ms), vx %ld Q8", (unsigned long)ms, PONG_SERVE_MS,
          (long)app_state()->vx);
    start(1, GM_BRAIN);
    p.pressed = PAD_A;
    app_step(APP_PERIOD_MS, &p);
    CHECK(app_state()->phase == PH_PLAY, "A serves on the first step (phase %u)", app_state()->phase);
}

static void test_p1_stick(void)
{
    printf("\n[2] player 1: full stick up reaches the top; inside the dead zone nothing moves\n");
    start(2, GM_BRAIN);
    pad_t p = pad_idle();
    p.y = 10;                                               /* < dead zone   */
    int32_t y0 = app_state()->p1y;
    steps(50, &p);
    CHECK(app_state()->p1y == y0, "stick at 10%%: paddle stayed at %ld px", (long)(y0 >> 8));
    p.y = 100;
    uint32_t ms = 0;
    while ((app_state()->p1y >> 8) > PONG_TOP && ms < 2000u) { app_step(APP_PERIOD_MS, &p); ms += APP_PERIOD_MS; }
    CHECK(ms <= 400u, "centre -> top in %lu ms (limit 400 ms)", (unsigned long)ms);
    p.y = -100;
    steps(200, &p);
    CHECK((app_state()->p1y >> 8) == PONG_BOTTOM + 1 - PONG_PAD_H, "and stops at the bottom: %ld px",
          (long)(app_state()->p1y >> 8));
}

static void test_fuzz(void)
{
    printf("\n[3] fuzz: one hour of random sticks, buttons, knob, remote commands - menu, all modes\n");
    app_init(7);
    rng = 777u;
    const uint32_t n = 3600u * 1000u / APP_PERIOD_MS;      /* 180 000 steps */
    uint32_t bad_ball = 0, bad_pad = 0, bad_score = 0, games = 0, modes = 0;
    int32_t vmax = 0;
    for (uint32_t i = 0; i < n; i++) {
        pad_t p = pad_random();
        if (rnd() % 4u == 0u) { app_remote((rnd() & 1u) ? 1 : -1); }
        uint8_t ph = app_state()->phase;
        app_step(APP_PERIOD_MS, &p);
        const app_state_t *s = app_state();
        if ((ph == PH_OVER || ph == PH_MENU) && s->phase == PH_SERVE) { games++; modes |= 1u << s->game; }
        int by = (int)(s->by >> 8);
        if (by < PONG_TOP || by > PONG_BOTTOM + 1 - PONG_BALL) { bad_ball++; }
        if ((s->p1y >> 8) < PONG_TOP || (s->p2y >> 8) < PONG_TOP ||
            (s->p1y >> 8) > PONG_BOTTOM + 1 - app_p1_h() || (s->p2y >> 8) > PONG_BOTTOM + 1 - app_p2_h()) { bad_pad++; }
        if (s->s1 > PONG_WIN || s->s2 > PONG_WIN) { bad_score++; }
        int32_t v = s->vx < 0 ? -s->vx : s->vx;
        if (v > vmax) { vmax = v; }
    }
    CHECK(bad_ball == 0u && bad_pad == 0u && bad_score == 0u,
          "%lu steps: ball off the field %lu, paddle off %lu, score > %d %lu; %lu games started",
          (unsigned long)n, (unsigned long)bad_ball, (unsigned long)bad_pad, PONG_WIN,
          (unsigned long)bad_score, (unsigned long)games);
    CHECK(modes == 7u, "all three modes were played (mask %lu of 7), %u power-ups taken",
          (unsigned long)modes, app_state()->items_taken);
    CHECK(vmax <= 640, "fastest |vx| %ld Q8 = %ld.%02ld px/step (cap 2.50)",
          (long)vmax, (long)(vmax / 256), (long)(vmax % 256 * 100 / 256));
}

static void test_determinism(void)
{
    printf("\n[4] determinism: same seed + same inputs = same game?\n");
    char a[80], b[80];
    for (int run = 0; run < 2; run++) {
        start(99, GM_BRAIN);
        rng = 2024u;
        for (int i = 0; i < 20000; i++) {
            pad_t p = pad_random();
            if (i % 5 == 0) { app_remote((rnd() & 1u) ? 1 : -1); }
            app_step(APP_PERIOD_MS, &p);
        }
        app_telemetry(run ? b : a, sizeof a);
    }
    CHECK(strcmp(a, b) == 0, "run 1 \"%s\"  run 2 \"%s\"", a, b);
}

static void test_failsafe(void)
{
    printf("\n[5] failsafe: the station goes silent - how long until the board's bot plays?\n");
    start(5, GM_BRAIN);
    pad_t p = pad_idle();
    uint32_t f0 = app_state()->failsafes;
    for (int i = 0; i < 20; i++) { app_remote(i & 1 ? 1 : -1); steps(5, &p); }  /* 2 s at 10 Hz */
    CHECK(app_state()->p2_mode == P2_REMOTE, "nudged at 10 Hz for 2 s: P2 is REMOTE");
    uint32_t ms = 0;
    while (app_state()->p2_mode == P2_REMOTE && ms < 5000u) { app_step(APP_PERIOD_MS, &p); ms += APP_PERIOD_MS; }
    CHECK(ms + 100u >= PONG_REMOTE_LOST - 20u && ms + 100u <= PONG_REMOTE_LOST + 20u,
          "LOCAL %lu ms after the last nudge (spec %u +/- 20 ms)",
          (unsigned long)(ms + 100u), PONG_REMOTE_LOST);
    CHECK(app_state()->failsafes == f0 + 1u, "failsafe counted once (%lu)", (unsigned long)app_state()->failsafes);
    app_remote(1);
    app_step(APP_PERIOD_MS, &p);
    CHECK(app_state()->p2_mode == P2_REMOTE, "one nudge brings the remote back in %u ms", APP_PERIOD_MS);
}

static void test_remote_dir(void)
{
    printf("\n[6] one remote command: which way, and how far?\n");
    start(6, GM_BRAIN);
    pad_t p = pad_idle();
    int32_t y0 = app_state()->p2y;
    app_remote(+1);
    steps(10, &p);
    int32_t up = (y0 - app_state()->p2y) >> 8;
    CHECK(up == 15, "+1 moved P2 up %ld px (spec: %u ms x 2.5 px/step = 15 px)", (long)up, PONG_REMOTE_HOLD);
    y0 = app_state()->p2y;
    app_remote(-1);
    steps(10, &p);
    CHECK(app_state()->p2y > y0, "-1 moves it down: %ld -> %ld px", (long)(y0 >> 8), (long)(app_state()->p2y >> 8));
    y0 = app_state()->p2y;
    app_remote(0);
    steps(10, &p);
    CHECK(app_state()->p2y == y0 && app_state()->p2_mode == P2_REMOTE, "0 = stay: P2 still at %ld px, still REMOTE",
          (long)(app_state()->p2y >> 8));
}

static void run_match(uint32_t seed, int remote, uint32_t *ms_out, uint32_t *fails_out, const char *who)
{
    start(seed, GM_BRAIN);
    uint32_t f0 = app_state()->failsafes;
    int32_t q_by[6] = {0}, q_vx[6] = {0}, q_vy[6] = {0}, q_p2[6] = {0};   /* 100 ms of lag */
    int q_h[6] = {0}, q_slow[6] = {0};
    int last = 0;
    uint32_t ms = 0;
    for (; ms < 30u * 60u * 1000u && app_state()->phase != PH_OVER; ms += APP_PERIOD_MS) {
        const app_state_t *s = app_state();
        for (int k = 5; k > 0; k--) {
            q_by[k] = q_by[k - 1]; q_vx[k] = q_vx[k - 1]; q_vy[k] = q_vy[k - 1]; q_p2[k] = q_p2[k - 1];
            q_h[k] = q_h[k - 1]; q_slow[k] = q_slow[k - 1];
        }
        q_by[0] = s->by >> 8; q_vx[0] = s->vx; q_vy[0] = s->vy; q_p2[0] = s->p2y >> 8;
        q_h[0] = app_p2_h(); q_slow[0] = s->slow_ms > 0;
        if (remote && (ms / APP_PERIOD_MS) % 5u == 0u) {
            last = remote_policy(q_by[5], q_vx[5], q_vy[5], q_p2[5], last, q_h[5], q_slow[5]);
            app_remote(last);
        }
        pad_t p = p1_bot(s);
        app_step(APP_PERIOD_MS, &p);
    }
    const app_state_t *s = app_state();
    uint32_t tries = s->p2_hits + s->p2_misses;
    printf("        %s: %u:%u in %lu s, P2 returned %lu of %lu (%lu%%), longest rally %u\n",
           who, s->s1, s->s2, (unsigned long)(ms / 1000u), (unsigned long)s->p2_hits,
           (unsigned long)tries, (unsigned long)(tries ? s->p2_hits * 100u / tries : 0u), s->max_rally);
    *ms_out = ms;
    *fails_out = s->failsafes - f0;
}

static void test_match(void)
{
    printf("\n[7] whole matches: P1 autopilot vs the board's bot, then 5 vs a 10 Hz remote\n");
    uint32_t ms, fails;
    run_match(42, 0, &ms, &fails, "vs BOT   ");
    CHECK(app_state()->phase == PH_OVER, "a match against the bot ends (%lu s): spin breaks endless rallies",
          (unsigned long)(ms / 1000u));
    /* One match is ~25 chances: too few to judge.  Five matches, summed. */
    uint32_t hits = 0, tries = 0, all_fails = 0;
    for (uint32_t seed = 40; seed < 45; seed++) {
        run_match(seed, 1, &ms, &fails, "vs REMOTE");
        hits  += app_state()->p2_hits;
        tries += app_state()->p2_hits + app_state()->p2_misses;
        all_fails += fails;
    }
    CHECK(tries && hits * 100u / tries >= 80u && all_fails == 0u,
          "a perfect brain over the 10 Hz link, 5 matches: returns %lu of %lu = %lu%% (>= 80%%), failsafes %lu",
          (unsigned long)hits, (unsigned long)tries, (unsigned long)(hits * 100u / tries), (unsigned long)all_fails);
}

static void test_draw(void)
{
    printf("\n[8] drawing: read-only, ball where the state says, cost of a frame\n");
    start(3, GM_BRAIN);
    pad_t p = pad_idle();
    steps(PONG_SERVE_MS / APP_PERIOD_MS + 20u, &p);   /* served, moving    */
    app_state_t before = *app_state();
    oled_clear();
    app_draw();
    CHECK(memcmp(&before, app_state(), sizeof before) == 0, "app_draw() changed no state");
    const app_state_t *s = app_state();
    int bx = (int)(s->bx >> 8), by = (int)(s->by >> 8);
    int lit = 0;
    for (int y = 0; y < OLED_H; y++) { for (int x = 0; x < OLED_W; x++) { lit += oled_get(x, y); } }
    CHECK(oled_get(bx, by) == 1 && oled_get(PONG_P1_X, (int)(s->p1y >> 8)) == 1,
          "ball (%d,%d) and paddle pixels lit; %d pixels lit", bx, by, lit);
    i2c_bytes = 0;
    oled_flush();
    uint32_t first = i2c_bytes;
    i2c_bytes = 0;
    oled_clear(); app_draw(); oled_flush();
    CHECK(first <= 8u * 129u + 64u, "first frame %lu bytes = %lu us at 400 kHz; a repeat frame %lu bytes",
          (unsigned long)first, (unsigned long)(first * 45u / 2u), (unsigned long)i2c_bytes);

    /* Main.c turns on oled_skip_unchanged(1): only pages that really changed go out. */
    oled_skip_unchanged(1);
    oled_clear(); app_draw(); oled_flush();                    /* panel = this frame */
    i2c_bytes = 0;
    oled_clear(); app_draw(); oled_flush();
    CHECK(i2c_bytes == 0u, "skip-unchanged on: the same frame again sends %lu bytes (want 0)",
          (unsigned long)i2c_bytes);
    start(8, GM_BOT);
    uint32_t frames = 0, bytes = 0, worst = 0;
    for (uint32_t ms = 0; ms < 60000u; ms += APP_PERIOD_MS) {    /* 60 s of play */
        pad_t q = p1_bot(app_state());
        app_step(APP_PERIOD_MS, &q);
        if (ms % 100u == 0u || ms % 100u == 40u) {               /* ~ every 50 ms */
            i2c_bytes = 0;
            oled_clear(); app_draw(); oled_flush();
            frames++; bytes += i2c_bytes;
            if (i2c_bytes > worst) { worst = i2c_bytes; }
        }
    }
    uint32_t avg = bytes / frames;
    /* Wokwi moved 1088 B in ~150 ms (6.6 fps measured), i.e. ~7.25 B/ms;
     * Main.c rests 10 ms after a late frame.  Estimated Wokwi frame rate: */
    uint32_t est_ms = avg * 4u / 29u + 10u;
    CHECK(avg <= 834u, "60 s of play: %lu frames, average %lu bytes (%lu of 8 pages), worst %lu;"
          " in Wokwi ~%lu ms a frame = ~%lu fps (R7 wants >= 8)",
          (unsigned long)frames, (unsigned long)avg, (unsigned long)((avg + 64u) / 129u), (unsigned long)worst,
          (unsigned long)est_ms, (unsigned long)(1000u / est_ms));
    oled_skip_unchanged(0);
}

static void test_telemetry(void)
{
    printf("\n[9] telemetry: 15 fields, and the longest frame fits the 80-byte buffer\n");
    char body[80];
    start(5, GM_BRAIN);
    int longest = 0;
    rng = 99u;
    for (int i = 0; i < 50000; i++) {
        pad_t p = pad_random();
        app_step(APP_PERIOD_MS, &p);
        int n = app_telemetry(body, sizeof body);
        if (n > longest) { longest = n; }
    }
    int fields = 1;
    for (const char *c = body; *c; c++) { fields += *c == ','; }
    CHECK(strncmp(body, "PONG,", 5) == 0 && fields == 15, "\"%s\" has %d fields", body, fields);
    CHECK(longest <= 64, "longest $PONG body %d bytes (limit 64, buffer 80)", longest);
}

static void test_pause(void)
{
    printf("\n[10] pause: B freezes the ball, B again releases it\n");
    start(10, GM_BRAIN);
    pad_t p = pad_idle();
    steps(PONG_SERVE_MS / APP_PERIOD_MS + 10u, &p);
    p.pressed = PAD_B; app_step(APP_PERIOD_MS, &p); p.pressed = 0;
    int32_t bx = app_state()->bx;
    steps(100, &p);
    CHECK(app_state()->phase == PH_PAUSE && app_state()->bx == bx, "paused 2 s: ball did not move");
    p.pressed = PAD_B; app_step(APP_PERIOD_MS, &p); p.pressed = 0;
    steps(5, &p);
    CHECK(app_state()->phase == PH_PLAY && app_state()->bx != bx, "resumed: ball moves again");
    p.pressed = PAD_B; app_step(APP_PERIOD_MS, &p);
    p.pressed = PAD_A; app_step(APP_PERIOD_MS, &p); p.pressed = 0;
    CHECK(app_state()->phase == PH_MENU, "pause, then A: back to the menu (phase %u)", app_state()->phase);
}

static void test_knob(void)
{
    printf("\n[11] knob: sets the serve speed; a dead ADC falls back to 3\n");
    pad_t p = pad_idle();
    uint32_t n = PONG_SERVE_MS / APP_PERIOD_MS + 1u;
    p.knob = 0;    start(11, GM_BRAIN); steps(n, &p); int32_t slow = app_state()->vx;
    p.knob = 1000; start(11, GM_BRAIN); steps(n, &p); int32_t fast = app_state()->vx;
    if (slow < 0) { slow = -slow; }
    if (fast < 0) { fast = -fast; }
    CHECK(app_state()->speed == 5 && fast > slow, "knob 0: |vx| %ld Q8, knob 1000: %ld Q8", (long)slow, (long)fast);
    p.adc_ok = 0; app_step(APP_PERIOD_MS, &p);
    CHECK(app_state()->speed == 3, "adc_ok = 0 (ADC not ready): speed %u", app_state()->speed);
}

static void test_health(void)
{
    printf("\n[15] health: does the watchdog logic feed, starve and force at the right times?\n");
    health_t h;
    health_init(&h, 4, 1500, 0);
    uint32_t now = 0;
    int v = -1;
    /* 1 s, everyone beating every 10..100 ms; checked every 250 ms */
    for (now = 10; now <= 1000; now += 10) {
        health_beat(&h, 0);
        if (now % 20 == 0)  { health_beat(&h, 1); }
        if (now % 50 == 0)  { health_beat(&h, 2); }
        if (now % 100 == 0) { health_beat(&h, 3); }
        if (now % 250 == 0) { v = health_check(&h, now); }
    }
    CHECK(v == HEALTH_FEED && h.feeds == 4u, "all beating: verdict %d, %lu feeds in 1 s",
          v, (unsigned long)h.feeds);

    /* the display task (index 2) hangs at t = 1000 */
    uint32_t first_starve = 0, force_at = 0;
    for (; now <= 4000 && !force_at; now += 10) {
        health_beat(&h, 0);
        if (now % 20 == 0)  { health_beat(&h, 1); }
        if (now % 100 == 0) { health_beat(&h, 3); }
        if (now % 250 == 0) {
            v = health_check(&h, now);
            if (v == HEALTH_STARVE && !first_starve) { first_starve = now; }
            if (v == HEALTH_FORCE) { force_at = now; }
        }
    }
    CHECK(h.missing == (1u << 2), "missing bitmap 0x%02lX (expected 0x04: display)",
          (unsigned long)h.missing);
    CHECK(first_starve == 1250u, "first starved check at %lu ms (hang at 1000 ms)",
          (unsigned long)first_starve);
    CHECK(force_at == 2500u, "software reset forced at %lu ms = %lu ms after the last feed (limit 1500)",
          (unsigned long)force_at, (unsigned long)(force_at - 1000u));

    /* one write lost to a race would look like this: a task that beat ONCE
     * in the window is still alive.  Counters cannot lose a beat. */
    health_init(&h, 2, 1500, 0);
    health_beat(&h, 0); health_beat(&h, 1);
    CHECK(health_check(&h, 250) == HEALTH_FEED, "one beat each in a window is enough to feed");
}

static void test_menu(void)
{
    printf("\n[12] menu: rows wrap, the bot's level, VS BOT ignores the station\n");
    app_init(13);
    CHECK(app_state()->phase == PH_MENU && app_state()->menu == GM_BRAIN, "power-on shows the menu on VS BRAIN");
    pad_t p = pad_idle();
    app_step(APP_PERIOD_MS, &p);
    p.y = 100;  app_step(APP_PERIOD_MS, &p);                 /* up from the top  */
    p.y = 100;  app_step(APP_PERIOD_MS, &p);                 /* held: no repeat  */
    CHECK(app_state()->menu == GM_TWO, "up from the first row wraps to 2 PLAYERS; holding moves once (row %u)",
          app_state()->menu);
    p.y = 0; app_step(APP_PERIOD_MS, &p);
    p.y = 100; app_step(APP_PERIOD_MS, &p); p.y = 0; app_step(APP_PERIOD_MS, &p);    /* -> VS BOT */
    p.x = 100; app_step(APP_PERIOD_MS, &p); p.x = 0; app_step(APP_PERIOD_MS, &p);    /* -> HARD   */
    p.x = 100; app_step(APP_PERIOD_MS, &p); p.x = 0; app_step(APP_PERIOD_MS, &p);    /* stays     */
    CHECK(app_state()->menu == GM_BOT && app_state()->level == LV_HARD, "VS BOT, level %u (HARD = %d)",
          app_state()->level, LV_HARD);
    p.pressed = PAD_A; app_step(APP_PERIOD_MS, &p); p.pressed = 0;
    CHECK(app_state()->game == GM_BOT && app_state()->phase == PH_SERVE, "A starts VS BOT");
    uint32_t f0 = app_state()->failsafes;
    int32_t y0 = app_state()->p2y;
    for (int i = 0; i < 100; i++) { app_remote(+1); app_step(APP_PERIOD_MS, &p); }
    CHECK(app_state()->p2_mode == P2_LOCAL && app_state()->failsafes == f0 && app_state()->p2y >= y0,
          "100 '+1' commands: P2 stays the bot (mode %u), no failsafe counted", app_state()->p2_mode);
    start(14, GM_TWO);
    for (int i = 0; i < 10; i++) { app_remote(+1); steps(5, &p); }
    CHECK(app_state()->game == GM_TWO && app_state()->p2_mode == P2_REMOTE,
          "2 PLAYERS: player 2's commands drive P2 (mode %u)", app_state()->p2_mode);
    oled_clear(); app_init(13); app_draw();
    int lit = 0;
    for (int y = 0; y < OLED_H; y++) { for (int x = 0; x < OLED_W; x++) { lit += oled_get(x, y); } }
    CHECK(lit > 300, "the menu draws (%d pixels lit)", lit);
}

static void test_powerups(void)
{
    printf("\n[13] power-ups: they appear, get taken, work, and wear off\n");
    start(77, GM_BOT);
    uint32_t seen_wide = 0, seen_slow = 0, spawned = 0, bad = 0, ms;
    int was_wide = 0, shrank_ok = 1;
    for (ms = 0; ms < 20u * 60u * 1000u; ms += APP_PERIOD_MS) {
        const app_state_t *s = app_state();
        if (s->phase == PH_OVER) { pad_t a = pad_idle(); a.pressed = PAD_A; app_step(APP_PERIOD_MS, &a); continue; }
        uint8_t it = s->item;
        pad_t p = p1_bot(s);
        app_step(APP_PERIOD_MS, &p);
        if (it == IT_NONE && s->item != IT_NONE) {
            spawned++;
            if (s->ix < 30 || s->ix + PONG_ITEM > 92 || s->iy < PONG_TOP || s->iy + PONG_ITEM > PONG_BOTTOM) { bad++; }
        }
        if (app_p1_h() == PONG_PAD_WIDE) { seen_wide++; }
        if (s->slow_ms) { seen_slow++; }
        if (was_wide && app_p1_h() == PONG_PAD_H && (s->p1y >> 8) > PONG_BOTTOM + 1 - PONG_PAD_H) { shrank_ok = 0; }
        was_wide = app_p1_h() == PONG_PAD_WIDE;
    }
    const app_state_t *s = app_state();
    CHECK(spawned > 20u && bad == 0u, "20 min: %lu power-ups appeared, all inside the middle of the court",
          (unsigned long)spawned);
    CHECK(s->items_taken > 5u && seen_wide > 0u && seen_slow > 0u,
          "%u taken; P1 was WIDE for %lu ms, the ball SLOW for %lu ms", s->items_taken,
          (unsigned long)seen_wide * APP_PERIOD_MS, (unsigned long)seen_slow * APP_PERIOD_MS);
    CHECK(shrank_ok, "a WIDE paddle that shrinks back stays inside the court");
}

static void test_jingle(void)
{
    printf("\n[14] sound: the jingle at game over plays its notes, then stops\n");
    start(15, GM_BRAIN);
    pad_t p = pad_idle();
    uint32_t ms = 0;
    while (app_state()->phase != PH_OVER && ms < 10u * 60u * 1000u) {   /* P1 idle: P2 wins */
        app_step(APP_PERIOD_MS, &p); ms += APP_PERIOD_MS;
    }
    uint32_t n0 = sounds;
    steps(100, &p);
    CHECK(app_state()->phase == PH_OVER && sounds - n0 == 3u && sound_hz_last == 262u,
          "lost %u:%u: %lu notes after the last point, last %lu Hz (lose tune: 3 notes, ends 262 Hz)",
          app_state()->s1, app_state()->s2, (unsigned long)(sounds - n0), (unsigned long)sound_hz_last);
}

int main(void)
{
    printf("host tests for app \"%s\" and the health monitor\n", APP_NAME);
    test_serve();
    test_p1_stick();
    test_fuzz();
    test_determinism();
    test_failsafe();
    test_remote_dir();
    test_match();
    test_draw();
    test_telemetry();
    test_pause();
    test_knob();
    test_menu();
    test_powerups();
    test_jingle();
    test_health();
    printf("\n%d checks, %d failed\n", checks, failures);
    return failures ? 1 : 0;
}
