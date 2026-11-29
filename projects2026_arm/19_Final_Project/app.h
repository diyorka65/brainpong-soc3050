/*
 * app.h - BrainPong: plug-in interface for the Lesson 19 template.
 *
 * Human (joystick on the board, W/S in the station) vs. an untrained brain
 * running on the station PC (ubrain), which learns to play while you watch.
 * Also: vs. the board's bot (3 levels) and 2 players on one keyboard.
 *
 * Contract with Main.c (unchanged from the template):
 *   app_init()      once, before the scheduler starts
 *   app_step()      APP task, every APP_PERIOD_MS, under app_lock
 *   app_draw()      DISPLAY task, ~20 Hz, under app_lock, READ-ONLY
 *   app_telemetry() TELEM task, 10 Hz, under app_lock
 *
 * One addition for the station's right player:
 *   app_remote()    SHELL task, on a $P2,<1|0|-1> frame (the brain, or the
 *                   second human's arrow keys) or a '+' / '-' key.
 *                   It writes only remote_dir/remote_seq (single writer),
 *                   app_step() only reads them, so no lock is needed:
 *                   both are single bytes and byte stores are atomic on M0+.
 *
 * Pure C: no stm32c031xx.h, no os_*() calls, no clocks. Time comes ONLY
 * from dt_ms, so the host harness (host/test_app.c) runs the same code.
 */
#ifndef APP_H
#define APP_H

#include <stddef.h>
#include <stdint.h>
#include "pad.h"

#define APP_NAME       "brainpong"
#define APP_PERIOD_MS  20u

/* ---- game constants (pixels unless noted) ---------------------------- */
#define PONG_HUD_H        9      /* score line                              */
#define PONG_TOP          (PONG_HUD_H + 1) /* first playable row            */
#define PONG_BOTTOM       63     /* last playable row                       */
#define PONG_PAD_H        14     /* paddle height                           */
#define PONG_PAD_WIDE     20     /* paddle height with the WIDE power-up    */
#define PONG_PAD_W        2
#define PONG_P1_X         2      /* left paddle column                      */
#define PONG_P2_X         124    /* right paddle column                     */
#define PONG_BALL         2      /* ball is BALL x BALL                     */
#define PONG_WIN          7      /* points to win                           */
#define PONG_SERVE_MS     1500u  /* countdown 3-2-1, then auto-serve        */
#define PONG_REMOTE_HOLD  120u   /* ms one command keeps P2 moving          */
#define PONG_REMOTE_LOST  500u   /* ms without a command -> on-board bot    */
#define PONG_ITEM         5      /* power-up box, px                        */
#define PONG_ITEM_LIFE    8000u  /* a power-up waits this long, then goes   */
#define PONG_EFFECT_MS    8000u  /* WIDE / SLOW last this long              */

enum { PH_SERVE = 0, PH_PLAY = 1, PH_PAUSE = 2, PH_OVER = 3, PH_MENU = 4 };
enum { P2_LOCAL = 0, P2_REMOTE = 1 };
enum { GM_BRAIN = 0, GM_BOT = 1, GM_TWO = 2, GM_COUNT = 3 };   /* menu rows */
enum { LV_EASY = 0, LV_NORMAL = 1, LV_HARD = 2 };
enum { IT_NONE = 0, IT_WIDE = 1, IT_SLOW = 2 };
/* telemetry flags */
#define FL_P1_WIDE  1u
#define FL_P2_WIDE  2u
#define FL_SLOW     4u

typedef struct {
    int32_t  bx, by;        /* ball top-left, Q8 (1/256 px)                  */
    int32_t  vx, vy;        /* ball velocity, Q8 px per 20 ms step           */
    int32_t  p1y, p2y;      /* paddle top rows, Q8                           */
    uint8_t  s1, s2;        /* scores                                        */
    uint8_t  phase;         /* PH_*                                          */
    uint8_t  p2_mode;       /* P2_LOCAL / P2_REMOTE                          */
    uint8_t  game;          /* GM_*: chosen in the menu                      */
    uint8_t  level;         /* LV_*: the bot's level in GM_BOT               */
    uint8_t  menu;          /* highlighted menu row                          */
    uint8_t  nav;           /* stick directions already acted on (edges)     */
    uint8_t  speed;         /* 1..5, from the knob                           */
    uint8_t  serve_dir;     /* 0 = towards P1, 1 = towards P2                */
    uint8_t  last_hit;      /* 1 = P1 touched the ball last, 2 = P2, 0 none  */
    uint8_t  last_point;    /* 1 = P1 scored last, 2 = P2, 0 none            */
    uint8_t  item;          /* IT_* on the court, or IT_NONE                 */
    uint8_t  ix, iy;        /* power-up box, top-left px                     */
    uint8_t  tune, tune_i;  /* jingle playing (0 none, 1 win, 2 lose), note  */
    uint16_t tune_ms;       /* time to the next note                         */
    uint16_t item_ms;       /* until the next power-up / until it goes       */
    uint16_t p1_wide_ms, p2_wide_ms, slow_ms;   /* effects still running    */
    uint16_t rally;         /* returns in the current rally                  */
    uint16_t max_rally;     /* longest in this game                          */
    uint16_t best_rally;    /* longest since power-on (survives restarts)    */
    uint16_t items_taken;
    uint32_t p2_hits, p2_misses;  /* how well the right player defends       */
    uint32_t phase_ms;      /* time spent in the current phase               */
    uint32_t remote_age_ms; /* time since the last remote command            */
    uint32_t failsafes;     /* REMOTE -> LOCAL transitions (survives restart)*/
    uint32_t time_ms;       /* game time, sum of dt_ms                       */
} app_state_t;

void app_init(uint32_t seed);
void app_step(uint32_t dt_ms, const pad_t *pad);
void app_draw(void);
int  app_telemetry(char *body, size_t n);
/* The same two, from a copy of the state taken under app_lock: Main.c draws
 * and formats outside the lock, so app_step never waits for them. */
void app_draw_from(const app_state_t *st);
int  app_telemetry_from(const app_state_t *st, char *body, size_t n);
void app_remote(int dir);             /* +1 up, 0 stay, -1 down (P2)       */

void app_sound(uint32_t hz, uint32_t ms);  /* provided by the platform      */

const app_state_t *app_state(void);

/* Paddle heights now, px (power-ups change them). */
int app_p1_h(void);
int app_p2_h(void);

#endif /* APP_H */
