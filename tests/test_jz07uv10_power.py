import subprocess
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "package-overlay/utils/jz07uv10-powerd/src"


class PowerTests(unittest.TestCase):
    def test_led_and_shutdown_across_boot_stages(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "test-power"
            result = subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-I", str(SOURCE),
                 "-x", "c", "-", "-o", str(binary)],
                input=r'''
#include <assert.h>
#include "power.h"

static void test_short_press_restarts_light_timer(void)
{
    struct power_state state = { 0 };

    power_ready(&state, 1000, 30);
    assert(power_light_on(&state, 30999));
    assert(!power_light_on(&state, 31000));
    power_key(&state, 32000, true);
    power_key(&state, 32100, false);
    assert(power_light_on(&state, 62099));
    assert(!power_light_on(&state, 62100));
    power_key(&state, 62500, true);
    power_key(&state, 62600, false);
    assert(power_light_on(&state, 92599));
    assert(!power_light_on(&state, 92600));
    assert(!power_take_shutdown(&state));
}

static void test_shutdown_handoff_stays_single(void)
{
    struct power_state early = { 0 };

    /* No long press may be inferred from a release without a down event. */
    power_key(&early, 1000, false);
    power_key(&early, 2000, true); /* also used for EVIOCGKEY at attach */
    power_tick(&early, 4999);
    assert(!early.shutdown_pending);
    power_tick(&early, 5000);
    assert(early.shutdown_pending);
    assert(!power_take_shutdown(&early));

    struct power_state service = early; /* snapshot lives in /tmp */
    power_ready(&service, 6000, 30);
    assert(power_take_shutdown(&service));
    power_tick(&service, 7000);
    power_key(&service, 7000, true); /* same key after event-device reattach */
    power_key(&service, 7100, false);
    assert(!power_take_shutdown(&service));

    early = (struct power_state){ 0 };
    power_key(&early, 1000, true);
    service = early;
    power_ready(&service, 2000, 30);
    power_tick(&service, 3999);
    assert(!power_take_shutdown(&service));
    power_tick(&service, 4000);
    assert(power_take_shutdown(&service));
    assert(!power_take_shutdown(&service));
}

static void test_release_waiting_in_new_reader_is_not_discarded(void)
{
    struct power_state state = { 0 };

    power_event(&state, 1000000, true, 0);
    uint64_t cutoff = state.last_event_us;
    power_event(&state, 1000000, true, cutoff);
    power_event(&state, 4000000, false, cutoff);
    power_ready(&state, 4001, 30);
    assert(power_take_shutdown(&state));
    assert(!power_take_shutdown(&state));
}

static void test_buffered_early_tap_does_not_shorten_first_light(void)
{
    struct power_state state = { 0 };

    power_ready(&state, 5000, 30);
    power_event(&state, 2000000, true, 0);
    power_event(&state, 2100000, false, 0);
    assert(power_light_on(&state, 34999));
    assert(!power_light_on(&state, 35000));
}

int main(void)
{
    test_short_press_restarts_light_timer();
    test_shutdown_handoff_stays_single();
    test_release_waiting_in_new_reader_is_not_discarded();
    test_buffered_early_tap_does_not_shorten_first_light();
    return 0;
}
''',
                text=True, capture_output=True,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            subprocess.run([binary], check=True, cwd=directory)
