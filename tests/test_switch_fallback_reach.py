"""The HID stick fallback (shared/runtime/switch_left_fallback.h, used when GameController leaves a Switch pad's sticks at zero)
is scaled by the stick's reach, as the HID path scales a Switch Pro Controller's (gamepad_hid_reach). #2417: a Pro Controller's
sticks stop at about 338..3621 of the 12-bit range, so the fallback alone gave 64-79 % of a full push and Link walked where he
should run. Measured on the reporter's log; the numbers below are its ranges."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / 'shared/runtime'
OOT_PAD = ROOT / 'games/oot/runtime/gamepad.m'

PROBE = r'''
#include <stdio.h>
#include <math.h>
#include <stdint.h>
#include "switch_left_fallback.h"
#include "gamepad_layout.h"
int main(void) {
    GamepadHidReach r[2] = {{0, 0}, {0, 0}};
    /* the reporter's right-up extreme and left-down extreme (HID LX 452..3531, LY 436..3621) */
    float up = switch_left_axis(3621), down = switch_left_axis(436), right = switch_left_axis(3531), left = switch_left_axis(452);
    printf("raw %.3f %.3f %.3f %.3f\n", up, down, right, left);
    float fy_up = gamepad_hid_reach(&r[1], up), fy_down = gamepad_hid_reach(&r[1], down);
    float fx_right = gamepad_hid_reach(&r[0], right), fx_left = gamepad_hid_reach(&r[0], left);
    float half = gamepad_hid_reach(&r[1], up / 2);
    printf("full %.3f %.3f %.3f %.3f half %.3f\n", fy_up, fy_down, fx_right, fx_left, half);
    int ok = fy_up > 0.999f && fy_down < -0.999f && fx_right > 0.999f && fx_left < -0.999f && fabsf(half - 0.5f / 0.85f) < 0.01f;
    puts(ok ? "PASS" : "FAIL");
    return !ok;
}
'''


@unittest.skipUnless(shutil.which('xcrun'), 'needs Apple command line tools')
class SwitchFallbackReach(unittest.TestCase):
    def test_a_full_push_reads_full(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp) / 'probe.c', Path(tmp) / 'probe'
            src.write_text(PROBE)
            build = subprocess.run(['xcrun', 'clang', '-std=c11', '-Wall', '-Wextra', '-Werror', f'-I{SHARED}', str(src), '-o', str(exe)],
                                   capture_output=True, text=True)
            self.assertEqual(build.returncode, 0, build.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
            self.assertIn('PASS', run.stdout, run.stdout)

    def test_ocarina_scales_and_resets_both_sticks(self):
        pad = OOT_PAD.read_text()
        core = (SHARED / 'gamepad_core.h').read_text()
        for stick in ('rawLeft', 'rawRight'):
            with self.subTest(stick=stick):
                reach = f'{stick}Reach'
                start = pad.index(f'switch_left_get(&{stick},')
                fallback = pad[start:pad.index('\n        }', start)]
                self.assertIn(f'gamepad_hid_reach(&{reach}[0],', fallback)
                self.assertIn(f'gamepad_hid_reach(&{reach}[1],', fallback)
                reset = rf'{stick} = \(SwitchLeftFallback\)\{{0\}};\s+memset\({reach}, 0, sizeof {reach}\);'
                self.assertEqual(len(re.findall(reset, core)), 2, 'reset when the source changes and when it disconnects')

if __name__ == '__main__':
    unittest.main()
