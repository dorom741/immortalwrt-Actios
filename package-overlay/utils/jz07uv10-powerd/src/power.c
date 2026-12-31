// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <linux/input.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "power.h"

#define STATE_DIR "/tmp/jz07uv10-powerd"
#define HANDOFF STATE_DIR "/ready"
#define SNAPSHOT STATE_DIR "/state"
#define GREEN_LED "/sys/class/leds/green:power/"
#define BIT_SET(bytes, bit) ((bytes)[(bit) / 8] & (1U << ((bit) % 8)))

static uint64_t monotonic_ms(void)
{
	struct timespec now;

	clock_gettime(CLOCK_MONOTONIC, &now);
	return now.tv_sec * 1000ULL + now.tv_nsec / 1000000;
}

static void set_led(const char *entry, const char *value)
{
	int fd = open(entry, O_WRONLY | O_CLOEXEC);

	if (fd < 0 || write(fd, value, strlen(value)) < 0)
		perror(entry);
	if (fd >= 0)
		close(fd);
}

static int find_power_key(bool *event_clock)
{
	glob_t events = { 0 };
	int found = -1;

	if (!glob("/dev/input/event*", GLOB_NOSORT, NULL, &events)) {
		for (size_t i = 0; i < events.gl_pathc; i++) {
			char name[64] = "";
			unsigned char keys[KEY_MAX / 8 + 1] = { 0 };
			int clock = CLOCK_MONOTONIC;
			int fd = open(events.gl_pathv[i], O_RDONLY | O_NONBLOCK | O_CLOEXEC);

			if (fd < 0)
				continue;
			if (ioctl(fd, EVIOCGNAME(sizeof(name)), name) >= 0 &&
			    !strcmp(name, "pm8941_pwrkey") &&
			    ioctl(fd, EVIOCGBIT(EV_KEY, sizeof(keys)), keys) >= 0 &&
			    BIT_SET(keys, KEY_POWER)) {
				*event_clock = ioctl(fd, EVIOCSCLOCKID, &clock) == 0;
				found = fd;
				break;
			}
			close(fd);
		}
	}
	globfree(&events);
	return found;
}

static void sync_key(int fd, struct power_state *state)
{
	unsigned char keys[KEY_MAX / 8 + 1] = { 0 };

	if (ioctl(fd, EVIOCGKEY(sizeof(keys)), keys) < 0 || !BIT_SET(keys, KEY_POWER))
		state->pressed = false;
	else
		power_key(state, monotonic_ms(), true);
}

static bool save_state(int fd, const struct power_state *state)
{
	if (pwrite(fd, state, sizeof(*state), 0) == sizeof(*state))
		return true;
	perror(SNAPSHOT);
	return false;
}

static bool read_key_events(int fd, struct power_state *state, bool event_clock,
			    bool *dropped)
{
	struct input_event events[16];
	ssize_t size;

	while ((size = read(fd, events, sizeof(events))) > 0) {
		for (size_t i = 0; i < size / sizeof(*events); i++) {
			const struct input_event *event = &events[i];

			if (event->type == EV_SYN && event->code == SYN_DROPPED) {
				*dropped = true;
				state->pressed = false;
			} else if (*dropped) {
				if (event->type == EV_SYN && event->code == SYN_REPORT) {
					sync_key(fd, state);
					*dropped = false;
				}
			} else if (event->type == EV_KEY && event->code == KEY_POWER &&
				   (event->value == 0 || event->value == 1)) {
				uint64_t now = event_clock ?
					event->input_event_sec * 1000ULL + event->input_event_usec / 1000 :
					monotonic_ms();

				power_key(state, now, event->value == 1);
			}
		}
	}
	return size < 0 && (errno == EAGAIN || errno == EINTR);
}

static int lock_state(bool early)
{
	struct stat dir;
	int fd;

	if (mkdir(STATE_DIR, 0700) && errno != EEXIST)
		return -1;
	if (lstat(STATE_DIR, &dir) || !S_ISDIR(dir.st_mode) || dir.st_uid ||
	    (dir.st_mode & 077)) {
		errno = EACCES;
		return -1;
	}
	/* Wake the early reader before waiting for its final snapshot. */
	if (!early) {
		fd = open(HANDOFF, O_CREAT | O_WRONLY | O_CLOEXEC, 0600);
		if (fd < 0)
			return -1;
		close(fd);
	}
	fd = open(SNAPSHOT, O_CREAT | O_RDWR | O_CLOEXEC, 0600);
	if (fd >= 0 && flock(fd, LOCK_EX) < 0) {
		close(fd);
		return -1;
	}
	return fd;
}

int main(int argc, char **argv)
{
	bool early = argc > 1 && !strcmp(argv[1], "--preinit");
	unsigned int timeout = 30;
	struct power_state state = { 0 };
	bool event_clock = false, dropped = false;
	int last_led = -1, fd = -1;
	int snapshot = lock_state(early);

	if (snapshot < 0) {
		perror(STATE_DIR);
		return 1;
	}
	if (pread(snapshot, &state, sizeof(state), 0) != sizeof(state))
		state = (struct power_state){ 0 };
	if (early && !access(HANDOFF, F_OK))
		return 0;
	if (!early) {
		char *end;
		unsigned long value = argc > 1 ? strtoul(argv[1], &end, 10) : 0;

		if (value && value <= 86400 && !*end)
			timeout = value;
		power_ready(&state, monotonic_ms(), timeout);
		if (!save_state(snapshot, &state))
			return 1;
		set_led(GREEN_LED "trigger", "none\n");
	}

	for (;;) {
		struct power_state previous = state;
		uint64_t now;
		int delay = early ? 100 : -1;
		bool shutdown;

		if (fd >= 0 && !read_key_events(fd, &state, event_clock, &dropped)) {
			close(fd);
			fd = -1;
			state.pressed = false;
		}
		if (fd < 0) {
			fd = find_power_key(&event_clock);
			if (fd >= 0) {
				dropped = false;
				sync_key(fd, &state);
			} else if (!early) {
				delay = 1000;
			}
		}

		now = monotonic_ms();
		if (fd >= 0)
			power_tick(&state, now);
		shutdown = power_take_shutdown(&state);
		if (!early) {
			int on = power_light_on(&state, now);

			if (on != last_led) {
				set_led(GREEN_LED "brightness", on ? "1\n" : "0\n");
				last_led = on;
			}
			if (on && (delay < 0 || state.light_until - now < (uint64_t)delay))
				delay = state.light_until - now;
		}
		if (fd >= 0 && state.pressed && !state.shutdown_pending && !state.shutdown_issued) {
			int remaining = state.pressed_at + LONG_PRESS_MS - now;

			if (delay < 0 || remaining < delay)
				delay = remaining;
		}
		if (memcmp(&state, &previous, sizeof(state)) && !save_state(snapshot, &state))
			return 1;
		if (shutdown && system("/sbin/poweroff"))
			fputs("jz07uv10-powerd: orderly poweroff failed\n", stderr);
		if (early && !access(HANDOFF, F_OK))
			return 0;

		struct pollfd input = { .fd = fd, .events = POLLIN };
		poll(&input, 1, delay);
	}
}
