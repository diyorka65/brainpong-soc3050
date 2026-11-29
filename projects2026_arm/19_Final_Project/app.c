/*
 * app.c - BRAINPONG.  You vs. a brain that starts knowing nothing.
 *
 * MENU (W/S or the stick to choose, A/SPACE to start):
 *   VS BRAIN    the right paddle is the ubrain agent in the station; it
 *               sends $P2,<1|0|-1> ten times a second and learns as it plays
 *   VS BOT      the board's own bot, EASY / NORMAL / HARD (A/D or stick left/right)
 *   2 PLAYERS   player 2 uses the station's UP/DOWN arrows (also via $P2)
 * In VS BRAIN and 2 PLAYERS, if no $P2 has arrived for PONG_REMOTE_LOST ms
 * the board's bot takes over: the FAILSAFE, and the fault we demonstrate.
 *
 * In a game:
 *   stick / W,S   your (left) paddle; quadratic response, so small pushes aim
 *   A (SPACE)     serve now / play again          B (P)  pause; in pause, A = menu
 *   knob (1..5)   ball speed at the next serve
 *   power-ups     the ball flies through a box:  W = WIDE paddle for whoever
 *                 hit the ball last,  S = SLOW ball for everyone, 8 s each
 *
 * Shape (same as the template's STEER):
 *   state      one struct, s, readable through app_state()
 *   step       integer arithmetic on s, driven only by dt_ms and the pad
 *   draw       reads s, writes pixels, changes nothing
 *   telemetry  $PONG,... at 10 Hz - the brain's eyes
 *
 * Q8 fixed point everywhere: 1/256 px.  No floats, no malloc.
 *
 * Owners (every line has one; every member can explain all of it):
 *   [DK] Komilov Diyor          state machine, menu, ball physics, collisions, host tests
 *   [AR] Atxamov Rashshodbek    controls, knob, sound + jingles, app_draw()
 *   [YI] Yusufxojayev Ibrohim   P2: app_remote(), failsafe, the bot and its levels,
 *                               app_telemetry()
 *   [OS] Ozodbek Sobirov        power-ups (and the station's brain and view)
 */
#include <stdio.h>
#include "oled.h"
#include "app.h"

/* ---- derived constants, Q8 ------------------------------------------- */
#define Q8(px)        ((int32_t)(px) * 256)
#define Y_MIN_Q       Q8(PONG_TOP)
#define BALL_Y_MAX_Q  Q8(PONG_BOTTOM + 1 - PONG_BALL)
#define P1_FACE_Q     Q8(PONG_P1_X + PONG_PAD_W)     /* ball's left edge hits this  */
#define P2_FACE_Q     Q8(PONG_P2_X - PONG_BALL)      /* ball's left edge at contact */
#define OUT_LEFT_Q    Q8(-PONG_BALL)
#define OUT_RIGHT_Q   Q8(OLED_W)
#define MID_Q         Q8((PONG_TOP + PONG_BOTTOM + 1) / 2)

#define P1_MAX_V      640     /* 2.5 px/step at full stick or a held key     */
#define P2_REMOTE_V   640     /* 2.5 px/step while a command is held         */
#define STICK_DEAD    15      /* stick dead zone, of 100                     */
#define NAV_AT        50      /* stick past 50 % = one menu step             */
#define VX_STEP       16      /* each return speeds the ball up by 1/16 px   */
#define VX_MAX        640     /* 2.5 px/step                                 */
#define VY_MAX        448     /* 1.75 px/step: P2 (2.5) can always catch up  */
#define NOTE_MS       130u

/* [YI] The bot's speed per level, Q8 px/step.  NORMAL is also the failsafe. */
static const int32_t bot_v[3] = { 192, 320, 480 };   /* 0.75, 1.25, 1.9 px  */
static const char *const level_name[3] = { "EASY", "NORMAL", "HARD" };

/* [AR] Jingles, Hz, 0-terminated. */
static const uint16_t tune_win[]  = { 523, 659, 784, 1047, 0 };
static const uint16_t tune_lose[] = { 392, 311, 262, 0 };

static app_state_t s;
static uint32_t    rng;                    /* xorshift32 - never 0           */

/* [YI] Written by the SHELL task only (single writer); read by app_step.
 * dir is stored before seq, so a new seq always comes with its dir. */
static volatile int8_t  remote_dir;
static volatile uint8_t remote_seq;
static uint8_t          seen_seq;          /* app_step's copy - app only     */
static int8_t           move_dir;          /* current command direction      */
static uint32_t         hold_ms;           /* how long it keeps going        */

/* ======================================================================= */
static uint32_t rand32(void)
{
    rng ^= rng << 13;
    rng ^= rng >> 17;
    rng ^= rng << 5;
    return rng;
}

static int32_t clamp(int32_t v, int32_t lo, int32_t hi)
{
    return v < lo ? lo : v > hi ? hi : v;
}

static int32_t iabs(int32_t v) { return v < 0 ? -v : v; }

static uint16_t tick_down(uint16_t t, uint32_t dt) { return t > dt ? (uint16_t)(t - dt) : 0u; }

const app_state_t *app_state(void) { return &s; }

int app_p1_h(void) { return s.p1_wide_ms ? PONG_PAD_WIDE : PONG_PAD_H; }
int app_p2_h(void) { return s.p2_wide_ms ? PONG_PAD_WIDE : PONG_PAD_H; }

static int32_t pad_max_q(int h) { return Q8(PONG_BOTTOM + 1 - h); }

/* [OS] Next power-up in 5..10 s. */
static uint16_t item_delay(void) { return (uint16_t)(5000u + rand32() % 5000u); }

/* [DK] Ball to the centre, waiting for a serve. */
static void centre_ball(void)
{
    s.bx = Q8((OLED_W - PONG_BALL) / 2);
    s.by = Q8((PONG_TOP + PONG_BOTTOM + 1 - PONG_BALL) / 2);
    s.vx = s.vy = 0;
    s.rally = 0;
    s.last_hit = 0;
    s.phase = PH_SERVE;
    s.phase_ms = 0;
}

/* [DK] A fresh match in the mode already chosen. */
static void new_game(void)
{
    s.s1 = s.s2 = 0;
    s.p1y = s.p2y = Q8((PONG_TOP + PONG_BOTTOM + 1 - PONG_PAD_H) / 2);
    s.serve_dir = (uint8_t)(rand32() & 1u);
    s.max_rally = 0;
    s.last_point = 0;
    s.item = IT_NONE;
    s.item_ms = item_delay();
    s.p1_wide_ms = s.p2_wide_ms = s.slow_ms = 0;
    s.p2_hits = s.p2_misses = 0;
    s.p2_mode = P2_LOCAL;
    s.remote_age_ms = PONG_REMOTE_LOST;     /* no opponent heard yet         */
    seen_seq = remote_seq;
    move_dir = 0;
    hold_ms = 0;
    centre_ball();
}

void app_init(uint32_t seed)
{
    rng = seed ? seed : 0x1234567u;
    uint32_t failsafes = s.failsafes;       /* these two survive a restart   */
    uint16_t best = s.best_rally;
    s = (app_state_t){0};
    s.failsafes = failsafes;
    s.best_rally = best;
    s.speed = 3;
    s.level = LV_NORMAL;
    s.game = GM_BRAIN;
    s.menu = GM_BRAIN;
    s.nav = 0xFFu;                          /* ignore a stick already pushed */
    new_game();
    s.phase = PH_MENU;
}

/* [YI] Called from the shell task: $P2,<1|0|-1> from the brain or player 2,
 * or the '+' / '-' keys.  +1 = up, -1 = down, 0 = stay (still a heartbeat).
 * Two byte stores; nothing else. */
void app_remote(int dir)
{
    remote_dir = (int8_t)(dir > 0 ? 1 : dir < 0 ? -1 : 0);
    remote_seq = (uint8_t)(remote_seq + 1u);
}

/* [AR] Start a jingle; played one note at a time by tune_step(). */
static void play_tune(uint8_t which)
{
    s.tune = which;
    s.tune_i = 0;
    s.tune_ms = 0;
}

static void tune_step(uint32_t dt_ms)
{
    if (!s.tune) { return; }
    if (s.tune_ms > dt_ms) { s.tune_ms = (uint16_t)(s.tune_ms - dt_ms); return; }
    const uint16_t *t = s.tune == 1 ? tune_win : tune_lose;
    if (t[s.tune_i] == 0u) { s.tune = 0; return; }
    app_sound(t[s.tune_i], NOTE_MS - 20u);
    s.tune_i++;
    s.tune_ms = NOTE_MS;
}

/* [DK] Launch from the centre. */
static void serve(void)
{
    int32_t v = 128 + (int32_t)s.speed * 64;            /* 0.75..1.75 px/step */
    s.vx = s.serve_dir ? v : -v;
    s.vy = (int32_t)(rand32() % 385u) - 192;            /* -0.75..+0.75       */
    if (iabs(s.vy) < 48) { s.vy = s.vy < 0 ? -48 : 48; }/* never dead flat    */
    s.phase = PH_PLAY;
    s.phase_ms = 0;
    app_sound(660, 40);
}

/* [DK] New vertical speed from where the ball met the paddle: centre = flat,
 * edge = steep.  The skill in Pong.  A little random spin: no two rallies
 * are the same (without it two perfect bots rallied forever - test [7]). */
static int32_t deflect(int32_t pad_y, int h)
{
    int32_t off  = (s.by + Q8(PONG_BALL) / 2) - (pad_y + Q8(h) / 2);
    int32_t spin = (int32_t)(rand32() % 97u) - 48;
    return clamp(off * 2 / 7 + spin, -VY_MAX, VY_MAX);
}

static int overlaps(int32_t pad_y, int h)
{
    return s.by + Q8(PONG_BALL) > pad_y && s.by < pad_y + Q8(h);
}

/* [DK] One point to P2 (to_p2 = 1) or to P1. */
static void point(int to_p2)
{
    if (to_p2) { s.s2++; } else { s.s1++; s.p2_misses++; }
    s.last_point = (uint8_t)(to_p2 ? 2 : 1);
    s.serve_dir = (uint8_t)(to_p2 ? 0 : 1);   /* the loser receives          */
    if (s.rally > s.max_rally)  { s.max_rally = s.rally; }
    if (s.rally > s.best_rally) { s.best_rally = s.rally; }
    s.item = IT_NONE;                         /* a fresh court               */
    s.item_ms = item_delay();
    centre_ball();
    if (s.s1 >= PONG_WIN || s.s2 >= PONG_WIN) {
        s.phase = PH_OVER;
        play_tune(s.s1 >= PONG_WIN || s.game == GM_TWO ? 1 : 2);
    } else {
        app_sound(220, 120);
    }
}

/* [AR] Player 1: the stick is a velocity, the dead zone stops drift.
 * Quadratic response: half a push = a quarter of the speed, so the Wokwi
 * joystick (dragged with the mouse) can aim, while a full push - or a held
 * W/S key in the station, which sends 100 - still runs. */
static void move_p1(const pad_t *pad, uint32_t dt_ms)
{
    int32_t y = pad->y;
    int32_t v = iabs(y) < STICK_DEAD ? 0 : -y * iabs(y) * P1_MAX_V / 10000;  /* up = up */
    s.p1y = clamp(s.p1y + v * (int32_t)dt_ms / (int32_t)APP_PERIOD_MS, Y_MIN_Q, pad_max_q(app_p1_h()));
}

/* [YI] The board's bot: follow the ball when it comes, else go home. */
static int32_t bot_velocity(int32_t speed)
{
    int h = app_p2_h();
    int32_t want = s.vx > 0 ? s.by + Q8(PONG_BALL) / 2 : MID_Q;
    int32_t err = want - (s.p2y + Q8(h) / 2);
    if (iabs(err) <= Q8(2)) { return 0; }
    return err > 0 ? speed : -speed;
}

/* [YI] Player 2: remote commands while they keep coming, else the bot. */
static void move_p2(uint32_t dt_ms)
{
    uint8_t seq = remote_seq;                       /* seq first, then dir   */
    int32_t v = 0;

    if (s.game == GM_BOT) {                         /* remote ignored        */
        seen_seq = seq;
        s.p2_mode = P2_LOCAL;
        v = bot_velocity(bot_v[s.level]);
    } else {
        if (seq != seen_seq) {
            seen_seq = seq;
            move_dir = remote_dir;
            hold_ms = PONG_REMOTE_HOLD;
            s.remote_age_ms = 0;
        } else if (s.remote_age_ms < PONG_REMOTE_LOST) {
            s.remote_age_ms += dt_ms;               /* saturates at LOST     */
        }
        uint8_t mode = s.remote_age_ms < PONG_REMOTE_LOST ? P2_REMOTE : P2_LOCAL;
        if (mode != s.p2_mode) {
            if (mode == P2_LOCAL) { s.failsafes++; app_sound(150, 200); }   /* lost */
            else                  { app_sound(1000, 40); }                  /* back */
            s.p2_mode = mode;
        }
        if (mode == P2_REMOTE) {
            if (hold_ms > 0) {                      /* 0 = stay: v stays 0   */
                v = -(int32_t)move_dir * P2_REMOTE_V;   /* +1 = up = smaller y */
                hold_ms = hold_ms > dt_ms ? hold_ms - dt_ms : 0;
            }
        } else {
            v = bot_velocity(bot_v[LV_NORMAL]);     /* the failsafe          */
        }
    }
    s.p2y = clamp(s.p2y + v * (int32_t)dt_ms / (int32_t)APP_PERIOD_MS, Y_MIN_Q, pad_max_q(app_p2_h()));
}

/* [OS] Power-ups: count effects down; spawn, expire and collect boxes. */
static void effects_step(uint32_t dt_ms)
{
    s.p1_wide_ms = tick_down(s.p1_wide_ms, dt_ms);
    s.p2_wide_ms = tick_down(s.p2_wide_ms, dt_ms);
    s.slow_ms    = tick_down(s.slow_ms, dt_ms);
    /* a paddle that just shrank may stick out of the court */
    s.p1y = clamp(s.p1y, Y_MIN_Q, pad_max_q(app_p1_h()));
    s.p2y = clamp(s.p2y, Y_MIN_Q, pad_max_q(app_p2_h()));
}

static void items_step(uint32_t dt_ms)
{
    if (s.item == IT_NONE) {
        if (s.item_ms > dt_ms) { s.item_ms = (uint16_t)(s.item_ms - dt_ms); return; }
        s.item = (uint8_t)(1u + rand32() % 2u);
        s.ix = (uint8_t)(36u + rand32() % 52u);                       /* 36..87  */
        s.iy = (uint8_t)(PONG_TOP + 2u + rand32() % (uint32_t)(PONG_BOTTOM - PONG_TOP - PONG_ITEM - 3));
        s.item_ms = PONG_ITEM_LIFE;
        return;
    }
    int bx = (int)(s.bx >> 8), by = (int)(s.by >> 8);
    int hit = bx + PONG_BALL > s.ix && bx < s.ix + PONG_ITEM &&
              by + PONG_BALL > s.iy && by < s.iy + PONG_ITEM;
    if (hit && s.last_hit) {
        if (s.item == IT_SLOW)    { s.slow_ms = PONG_EFFECT_MS; }
        else if (s.last_hit == 1) { s.p1_wide_ms = PONG_EFFECT_MS; }
        else                      { s.p2_wide_ms = PONG_EFFECT_MS; }
        s.items_taken++;
        s.item = IT_NONE;
        s.item_ms = item_delay();
        app_sound(1400, 60);
    } else if (s.item_ms > dt_ms) {
        s.item_ms = (uint16_t)(s.item_ms - dt_ms);
    } else {                                                          /* expired */
        s.item = IT_NONE;
        s.item_ms = item_delay();
    }
}

/* [DK] Move the ball, bounce, return, score.  SLOW halves the movement. */
static void move_ball(uint32_t dt_ms)
{
    int32_t div = s.slow_ms ? 2 * (int32_t)APP_PERIOD_MS : (int32_t)APP_PERIOD_MS;
    int32_t px = s.bx;
    s.bx += s.vx * (int32_t)dt_ms / div;
    s.by += s.vy * (int32_t)dt_ms / div;

    if (s.by < Y_MIN_Q)      { s.by = 2 * Y_MIN_Q - s.by;      s.vy = -s.vy; app_sound(440, 15); }
    if (s.by > BALL_Y_MAX_Q) { s.by = 2 * BALL_Y_MAX_Q - s.by; s.vy = -s.vy; app_sound(440, 15); }
    s.by = clamp(s.by, Y_MIN_Q, BALL_Y_MAX_Q);

    /* Crossing test, not a position test: no tunnelling at any speed. */
    if (s.vx < 0 && px >= P1_FACE_Q && s.bx < P1_FACE_Q && overlaps(s.p1y, app_p1_h())) {
        s.bx = P1_FACE_Q;
        s.vx = clamp(-s.vx + VX_STEP, -VX_MAX, VX_MAX);
        s.vy = deflect(s.p1y, app_p1_h());
        s.rally++;
        s.last_hit = 1;
        app_sound(880, 30);
    } else if (s.vx > 0 && px <= P2_FACE_Q && s.bx > P2_FACE_Q && overlaps(s.p2y, app_p2_h())) {
        s.bx = P2_FACE_Q;
        s.vx = clamp(-s.vx - VX_STEP, -VX_MAX, VX_MAX);
        s.vy = deflect(s.p2y, app_p2_h());
        s.rally++;
        s.last_hit = 2;
        s.p2_hits++;
        app_sound(990, 30);
    }

    if (s.bx < OUT_LEFT_Q)       { point(1); }
    else if (s.bx > OUT_RIGHT_Q) { point(0); }
}

/* [DK] Stick directions that became true this step: 1 up, 2 down, 4 left, 8 right. */
static uint8_t nav_edges(const pad_t *pad)
{
    uint8_t now = (uint8_t)((pad->y >  NAV_AT ? 1u : 0u) | (pad->y < -NAV_AT ? 2u : 0u) |
                            (pad->x < -NAV_AT ? 4u : 0u) | (pad->x >  NAV_AT ? 8u : 0u));
    uint8_t edges = (uint8_t)(now & (uint8_t)~s.nav);
    s.nav = now;
    return edges;
}

/* [DK] The menu: up/down choose a row, left/right the bot's level, A starts. */
static void menu_step(const pad_t *pad)
{
    seen_seq = remote_seq;                          /* no stale command later */
    uint8_t e = nav_edges(pad);
    if (e & 1u) { s.menu = (uint8_t)((s.menu + GM_COUNT - 1u) % GM_COUNT); app_sound(700, 15); }
    if (e & 2u) { s.menu = (uint8_t)((s.menu + 1u) % GM_COUNT);            app_sound(700, 15); }
    if (s.menu == GM_BOT && (e & 4u) && s.level > LV_EASY) { s.level--; app_sound(600, 15); }
    if (s.menu == GM_BOT && (e & 8u) && s.level < LV_HARD) { s.level++; app_sound(800, 15); }
    if (pad->pressed & PAD_A) {
        s.game = s.menu;
        new_game();
        app_sound(990, 60);
    }
}

void app_step(uint32_t dt_ms, const pad_t *pad)
{
    s.time_ms  += dt_ms;
    s.phase_ms += dt_ms;
    tune_step(dt_ms);

    /* [AR] knob -> speed, read every step so the HUD shows it live;
     * if the pad says the ADC is not ready (adc_ok = 0), a fixed 3. */
    s.speed = (uint8_t)(pad->adc_ok ? 1 + clamp(pad->knob, 0, 1000) * 5 / 1001 : 3);

    switch (s.phase) {
    case PH_MENU:
        menu_step(pad);
        return;
    case PH_OVER:
        if (pad->pressed & PAD_A)      { new_game(); app_sound(660, 60); }
        else if (pad->pressed & PAD_B) { s.phase = PH_MENU; s.phase_ms = 0; s.nav = 0xFFu; }
        return;                                   /* frozen until then      */
    case PH_PAUSE:
        if (pad->pressed & PAD_B)      { s.phase = PH_PLAY; s.phase_ms = 0; }
        else if (pad->pressed & PAD_A) { s.phase = PH_MENU; s.phase_ms = 0; s.nav = 0xFFu; }
        return;
    case PH_SERVE:
        move_p1(pad, dt_ms);
        move_p2(dt_ms);
        effects_step(dt_ms);
        if ((pad->pressed & PAD_A) || s.phase_ms >= PONG_SERVE_MS) { serve(); }
        return;
    default:                                      /* PH_PLAY                */
        if (pad->pressed & PAD_B) { s.phase = PH_PAUSE; s.phase_ms = 0; return; }
        move_p1(pad, dt_ms);
        move_p2(dt_ms);
        effects_step(dt_ms);
        move_ball(dt_ms);
        if (s.phase == PH_PLAY) { items_step(dt_ms); }
        return;
    }
}

/* ======================================================================= */
/* [AR] Drawing: read-only view of s.  6 x 8 px characters.
 * No printf family here on purpose: newlib's formatter is the deepest stack
 * user in the display task (stats: 172 of 224 words with snprintf, over the
 * 75 % limit).  Two tiny builders write into a caller's buffer instead.    */
static int put_s(char *b, int i, const char *t)      /* append a string      */
{
    while (*t) { b[i++] = *t++; }
    b[i] = 0;
    return i;
}

static int put_u(char *b, int i, unsigned v)         /* append a number      */
{
    char d[6];
    int n = 0;
    do { d[n++] = (char)('0' + v % 10u); v /= 10u; } while (v && n < 5);
    while (n) { b[i++] = d[--n]; }
    b[i] = 0;
    return i;
}
static void text_c(int y, const char *t)
{
    int len = 0;
    while (t[len]) { len++; }
    oled_text(OLED_W / 2 - len * 3, y, t, OLED_ON);
}

static int h1(const app_state_t *d) { return d->p1_wide_ms ? PONG_PAD_WIDE : PONG_PAD_H; }
static int h2(const app_state_t *d) { return d->p2_wide_ms ? PONG_PAD_WIDE : PONG_PAD_H; }

static void box(int x, int y, int w, int h)
{
    oled_fill_rect(x, y, w, h, OLED_OFF);
    oled_rect(x, y, w, h, OLED_ON);
}

static const char *p2_name(const app_state_t *d)
{
    if (d->game == GM_BOT)       { return "BOT"; }
    if (d->p2_mode == P2_LOCAL)  { return "BOT"; }           /* the failsafe  */
    return d->game == GM_TWO ? "P2" : "BRAIN";
}

static void draw_menu(const app_state_t *d)
{
    char line[24];
    text_c(0, "B R A I N P O N G");
    oled_hline(0, 9, OLED_W, OLED_ON);
    static const char *const rows[GM_COUNT] = { "VS BRAIN", "VS BOT", "2 PLAYERS" };
    for (int i = 0; i < GM_COUNT; i++) {
        int y = 14 + i * 11;
        int k = put_s(line, 0, rows[i]);
        if (i == GM_BOT) {
            k = put_s(line, k, " <");
            k = put_s(line, k, level_name[d->level]);
            put_s(line, k, ">");
        }
        oled_text(14, y, line, OLED_ON);
        if (i == d->menu) { oled_text(4, y, ">", OLED_ON); }
    }
    oled_hline(0, 47, OLED_W, OLED_ON);
    put_u(line, put_s(line, 0, "W/S SPACE  BEST "), d->best_rally);
    text_c(52, line);
}

static void draw_item(const app_state_t *d)
{
    oled_rect(d->ix, d->iy, PONG_ITEM, PONG_ITEM, OLED_ON);
    if (d->item == IT_WIDE) { oled_vline(d->ix + 2, d->iy + 1, PONG_ITEM - 2, OLED_ON); }  /* | */
    else                   { oled_pixel(d->ix + 2, d->iy + 2, OLED_ON); }                  /* . */
}

/* Draws from a COPY of the state: Main.c's display task takes the copy under
 * app_lock (84 bytes, microseconds) and draws with the lock released, so the
 * app task never waits for a frame to be drawn (stats: app resp max 65 ms
 * when drawing ran under the lock). */
void app_draw_from(const app_state_t *d)
{
    if (d->phase == PH_MENU) { draw_menu(d); return; }

    char line[24];
    put_u(line, put_s(line, 0, d->game == GM_TWO ? "P1 " : "YOU "), d->s1);
    oled_text(0, 0, line, OLED_ON);
    if (d->slow_ms) { oled_text(49, 0, "SLOW", OLED_ON); }
    else {
        int k = put_u(line, put_s(line, 0, "R"), d->rally % 100u);
        if (d->rally % 100u < 10u) { k = put_s(line, k, " "); }       /* %-2u      */
        put_u(line, put_s(line, k, " S"), d->speed);
        oled_text(46, 0, line, OLED_ON);
    }
    int n = put_s(line, put_s(line, put_u(line, 0, d->s2), " "), p2_name(d));
    oled_text(OLED_W - n * 6, 0, line, OLED_ON);                /* right-aligned */
    oled_hline(0, PONG_HUD_H, OLED_W, OLED_ON);

    for (int y = PONG_TOP + 1; y <= PONG_BOTTOM; y += 4) {    /* the net     */
        oled_vline(OLED_W / 2 - 1, y, 2, OLED_ON);
    }
    if (d->item != IT_NONE) { draw_item(d); }
    oled_fill_rect(PONG_P1_X, (int)(d->p1y >> 8), PONG_PAD_W, h1(d), OLED_ON);
    oled_fill_rect(PONG_P2_X, (int)(d->p2y >> 8), PONG_PAD_W, h2(d), OLED_ON);

    if (d->phase == PH_OVER) {
        const char *who = d->s1 >= PONG_WIN ? (d->game == GM_TWO ? "P1 WINS" : "YOU WIN")
                        : d->game == GM_TWO ? "P2 WINS"
                        : d->game == GM_BOT ? "BOT WINS" : "BRAIN WINS";
        box(10, 17, 108, 40);
        text_c(21, who);
        put_u(line, put_s(line, put_u(line, put_s(line, 0, "rally "), d->max_rally), " best "), d->best_rally);
        text_c(33, line);
        text_c(45, "A:again B:menu");
        return;
    }
    oled_fill_rect((int)(d->bx >> 8), (int)(d->by >> 8), PONG_BALL, PONG_BALL, OLED_ON);

    if (d->phase == PH_SERVE) {                      /* 3 - 2 - 1             */
        uint32_t left = d->phase_ms >= PONG_SERVE_MS ? 0u : PONG_SERVE_MS - d->phase_ms;
        char digit[2] = { (char)('1' + (left > 0u ? (left - 1u) * 3u / PONG_SERVE_MS : 0u)), 0 };
        box(OLED_W / 2 - 7, 17, 13, 12);
        oled_text(OLED_W / 2 - 3, 19, digit, OLED_ON);
        if (d->last_point && d->phase_ms < 1000u) {   /* who just scored       */
            put_s(line, put_s(line, 0, d->last_point == 1 ? (d->game == GM_TWO ? "P1" : "YOU") : p2_name(d)), " +1");
            int len = 0;
            while (line[len]) { len++; }
            box(OLED_W / 2 - len * 3 - 3, 44, len * 6 + 5, 12);
            text_c(46, line);
        }
    } else if (d->phase == PH_PAUSE) {
        box(22, 24, 84, 24);
        text_c(27, "PAUSE");
        text_c(37, "P:go A:menu");
    }
}

/* [YI] PONG,<ms>,<bx>,<by>,<vx Q8>,<vy Q8>,<p1y>,<p2y>,<s1>,<s2>,<rally>,<mode>,<phase>,<game>,<flags>
 * px for positions (top-left), Q8 per 20 ms for velocity; flags: 1 = P1 wide,
 * 2 = P2 wide, 4 = slow ball.  <= 64 chars, the TELEM task's buffer is 80. */
int app_telemetry_from(const app_state_t *d, char *body, size_t n)
{
    unsigned flags = (d->p1_wide_ms ? FL_P1_WIDE : 0u) | (d->p2_wide_ms ? FL_P2_WIDE : 0u) |
                     (d->slow_ms ? FL_SLOW : 0u);
    return snprintf(body, n, "PONG,%lu,%ld,%ld,%ld,%ld,%ld,%ld,%u,%u,%u,%u,%u,%u,%u",
                    (unsigned long)d->time_ms, (long)(d->bx >> 8), (long)(d->by >> 8),
                    (long)d->vx, (long)d->vy, (long)(d->p1y >> 8), (long)(d->p2y >> 8),
                    (unsigned)d->s1, (unsigned)d->s2, (unsigned)d->rally,
                    (unsigned)d->p2_mode, (unsigned)d->phase, (unsigned)d->game, flags);
}

void app_draw(void)                         { app_draw_from(&s); }
int  app_telemetry(char *body, size_t n)    { return app_telemetry_from(&s, body, n); }
