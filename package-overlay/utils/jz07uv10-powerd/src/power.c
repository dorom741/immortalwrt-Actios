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
#include <sys/sysmacros.h>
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

static int open_power_key(const char *path, bool *event_clock)
{
	char name[64] = "";
	unsigned char keys[KEY_MAX / 8 + 1] = { 0 };
	int clock = CLOCK_MONOTONIC;
	int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);

	if (fd < 0)
		return -1;
	if (ioctl(fd, EVIOCGNAME(sizeof(name)), name) >= 0 &&
	    !strcmp(name, "pm8941_pwrkey") &&
	    ioctl(fd, EVIOCGBIT(EV_KEY, sizeof(keys)), keys) >= 0 &&
	    BIT_SET(keys, KEY_POWER)) {
		*event_clock = ioctl(fd, EVIOCSCLOCKID, &clock) == 0;
		return fd;
	}
	close(fd);
	return -1;
}

static int find_power_key_at(const char *pattern, bool *event_clock)
{
	glob_t events = { 0 };
	int found = -1;

	if (!glob(pattern, GLOB_NOSORT, NULL, &events)) {
		for (size_t i = 0; i < events.gl_pathc; i++) {
			found = open_power_key(events.gl_pathv[i], event_clock);
			if (found >= 0)
				break;
		}
	}
	globfree(&events);
	return found;
}

/* A key added after early mkdev() may not have a node until coldplug. */
static int open_key_from_sysfs(bool *event_clock)
{
	glob_t events = { 0 };
	char node[64];
	int fd = -1;

	snprintf(node, sizeof(node), "/dev/.jz07uv10-power-key-%ld", (long)getpid());
	if (!glob("/sys/class/input/event*/device/name", GLOB_NOSORT, NULL, &events)) {
		for (size_t i = 0; i < events.gl_pathc; i++) {
			char name[64], dev[128];
			unsigned int major, minor;
			FILE *file = fopen(events.gl_pathv[i], "r");
			bool match = file && fgets(name, sizeof(name), file) &&
				     !strcmp(name, "pm8941_pwrkey\n");

			if (file)
				fclose(file);
			if (!match)
				continue;
			size_t prefix = strlen(events.gl_pathv[i]) - strlen("/device/name");
			if (prefix + sizeof("/dev") > sizeof(dev))
				continue;
			snprintf(dev, sizeof(dev), "%.*s/dev", (int)prefix, events.gl_pathv[i]);
			file = fopen(dev, "r");
			if (!file)
				continue;
			match = fscanf(file, "%u:%u", &major, &minor) == 2;
			fclose(file);
			if (!match || mknod(node, S_IFCHR | 0600, makedev(major, minor)))
				continue;
			fd = open_power_key(node, event_clock);
			unlink(node);
			if (fd >= 0)
				break;
		}
	}
	globfree(&events);
	return fd;
}

static int find_power_key(bool *event_clock)
{
	int fd = find_power_key_at("/dev/input/event*", event_clock);

	/* procd's preinit mkdev() creates flat nodes in the first /dev tmpfs. */
	if (fd < 0)
		fd = find_power_key_at("/dev/event*", event_clock);
	return fd < 0 ? open_key_from_sysfs(event_clock) : fd;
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
			    bool *dropped, uint64_t cutoff)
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
				if (event_clock) {
					uint64_t when = event->input_event_sec * 1000000ULL +
							event->input_event_usec;
					power_event(state, when, event->value == 1, cutoff);
				} else {
					power_key(state, monotonic_ms(), event->value == 1);
				}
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
	int last_led = -1;
	/* Open the second evdev queue before waking the early owner. */
	int fd = early ? -1 : find_power_key(&event_clock);
	bool check_initial_key;
	int snapshot = lock_state(early);
	uint64_t cutoff;

	if (snapshot < 0) {
		perror(STATE_DIR);
		return 1;
	}
	if (pread(snapshot, &state, sizeof(state), 0) != sizeof(state))
		state = (struct power_state){ 0 };
	cutoff = event_clock ? state.last_event_us : 0;
	check_initial_key = fd >= 0 && (state.ready || !state.pressed);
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

		if (fd >= 0 && !read_key_events(fd, &state, event_clock, &dropped, cutoff)) {
			close(fd);
			fd = -1;
			cutoff = 0;
			state.pressed = false;
		}
		if (check_initial_key && fd >= 0)
			sync_key(fd, &state);
		check_initial_key = false;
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
