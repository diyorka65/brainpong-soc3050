/*
 * host/sitl_shim.c - the platform calls app.c makes, for the closed-loop
 * test tools/station/test_brainpong.py.  That test compiles app.c +
 * _lib/oled.c + this file into a shared library and plays the REAL game
 * against the REAL Python agent, with the station's 100 ms of delay.
 */
#include <stddef.h>
#include <stdint.h>
#include "app.h"
#include "i2c.h"

uint32_t shim_sounds;
void app_sound(uint32_t hz, uint32_t ms) { (void)hz; (void)ms; shim_sounds++; }

int i2c_write_read(uint8_t addr, const uint8_t *w, size_t wn, uint8_t *r, size_t rn)
{
    (void)addr; (void)w; (void)wn; (void)r; (void)rn;
    return I2C_OK;
}
