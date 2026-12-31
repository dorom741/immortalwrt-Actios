/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef JZ07UV10_POWER_H
#define JZ07UV10_POWER_H

#include <stdbool.h>
#include <stdint.h>

#define LONG_PRESS_MS 3000

struct power_state {
	uint64_t pressed_at;
	uint64_t light_until;
	unsigned int light_timeout;
	bool pressed;
	bool ready;
	bool shutdown_pending;
	bool shutdown_issued;
};

static inline void power_ready(struct power_state *state, uint64_t now,
			       unsigned int timeout)
{
	state->light_timeout = timeout;
	if (!state->ready)
		state->light_until = now + timeout * 1000ULL;
	state->ready = true;
}

static inline bool power_light_on(const struct power_state *state, uint64_t now)
{
	return state->ready && !state->shutdown_issued && now < state->light_until;
}

static inline void power_tick(struct power_state *state, uint64_t now)
{
	if (state->pressed && !state->shutdown_issued &&
	    now >= state->pressed_at + LONG_PRESS_MS)
		state->shutdown_pending = true;
}

static inline void power_key(struct power_state *state, uint64_t now, bool pressed)
{
	if (state->pressed == pressed)
		return;
	if (pressed) {
		state->pressed_at = now;
	} else {
		power_tick(state, now);
		if (state->ready && !state->shutdown_pending && !state->shutdown_issued)
			state->light_until = now + state->light_timeout * 1000ULL;
	}
	state->pressed = pressed;
}

static inline bool power_take_shutdown(struct power_state *state)
{
	if (!state->ready || !state->shutdown_pending || state->shutdown_issued)
		return false;
	state->shutdown_pending = false;
	state->shutdown_issued = true;
	return true;
}

#endif
