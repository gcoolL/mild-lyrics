# `supervise.py`

## 2026-12-08: Stop-Process is not a crash; a hang is

Two faults the test pass found (mild-lyrics/performance.md):

* **Stop-Process restarted the app.** PowerShell's Stop-Process ends a process with exit code
  0xFFFFFFFF (-1), which `is_crash` took for an NTSTATUS error, so the window came back 1.1 s
  later. `_KILLED` (0xFFFFFFFF) is now left alone like Ctrl+C's exit; taskkill /F (1) already was.
* **A hung window was never noticed.** The window's `up()` now writes a `beat` counter to the
  session file at least every BEAT_S (10 s) while it runs. `_wait` polls every POLL_S (5 s); when
  the beat stands still for HANG_S (60 s) while the window is up and not quitting, the child is
  ended and restarted as after a crash (crash log kept as "not responding"). The window's toast
  then says it "stopped responding". Time asleep does not count: each poll adds at most
  2 x POLL_S.

Tests: tests/test_supervise.py (9), with a child that hangs once and one that keeps beating.

## 2026-12-24

- The session file is in XDG_RUNTIME_DIR where there is one: in a shared /tmp another user's file of that
  name (it is only the process number) could not be removed, and the start failed.
