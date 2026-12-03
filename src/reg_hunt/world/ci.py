"""The mock CI and the bug reports it leads to.

We cannot build and run the kernel here. So the mock CI knows which bugs were
planted, and it "detects" each one a few commits after it lands. That delay is
realistic: real tests often catch a bug days later, after other commits piled up.

The failure log looks like a real kernel log for that kind of bug: a KASAN report, a
kmemleak report, a hung task, or a NULL pointer crash. Like a real log, it names the
function where things went wrong, but not the commit that caused it.
"""

import random

from reg_hunt.world.mutations import Bug, BugKind

# Test names by kind of bug. The same test can catch different bugs.
TESTS = {
    BugKind.OFF_BY_ONE: ["traffic_stress_rx_tx", "channels_reconfig_loop"],
    BugKind.IGNORED_ERROR: ["fault_injection_fw_cmd", "probe_remove_error_paths"],
    BugKind.MEMORY_LEAK: ["kmemleak_scan_after_reload", "driver_reload_x100"],
    BugKind.MISSING_UNLOCK: ["devlink_reload_parallel", "sriov_enable_disable_loop"],
}

_CARDS = ["ConnectX-6 Dx", "ConnectX-7", "BlueField-3"]


def failure_log(bug: Bug, rng: random.Random) -> str:
    """A kernel log excerpt for the bug, as the CI machine would capture it."""
    function = bug.change.function
    offset = f"0x{rng.randrange(0x20, 0x400):x}/0x{rng.randrange(0x400, 0x1200):x}"
    address = f"ffff8881{rng.randrange(16**8):08x}"
    pid = rng.randrange(1000, 30000)
    if bug.kind is BugKind.OFF_BY_ONE:
        lines = [
            f"BUG: KASAN: slab-out-of-bounds in {function}+{offset} [mlx5_core]",
            f"Read of size 8 at addr {address} by task ethtool/{pid}",
            "Call Trace:",
            " <TASK>",
            " dump_stack_lvl+0x4a/0x80",
            " kasan_report+0xb4/0xf0",
            f" {function}+{offset} [mlx5_core]",
        ]
    elif bug.kind is BugKind.IGNORED_ERROR:
        lines = [
            f"mlx5_core 0000:08:00.0: {function}: injected failure (fault_injection)",
            "BUG: kernel NULL pointer dereference, address: "
            f"00000000000000{rng.randrange(16, 255):02x}",
            "Oops: 0000 [#1] PREEMPT SMP NOPTI",
            f"RIP: 0010:{function}+{offset} [mlx5_core]",
            "Call Trace:",
            " <TASK>",
            f" {function}+{offset} [mlx5_core]",
        ]
    elif bug.kind is BugKind.MEMORY_LEAK:
        lines = [
            "unreferenced object 0x" + address + f" (size {rng.choice([64, 128, 256, 512])}):",
            f'  comm "modprobe", pid {pid}, jiffies 42949{rng.randrange(10000, 99999)}',
            "  backtrace (crc 3f2a1b9c):",
            "    __kmalloc_noprof+0x2d1/0x3f0",
            f"    {function}+{offset} [mlx5_core]",
            "kmemleak: 1 new suspected memory leak (see /sys/kernel/debug/kmemleak)",
        ]
    else:
        lines = [
            f"INFO: task kworker/u64:{rng.randrange(1, 9)}:{pid} "
            "blocked for more than 122 seconds.",
            "Call Trace:",
            " <TASK>",
            " __schedule+0x3a5/0xb60",
            " schedule+0x27/0x90",
            " __mutex_lock.constprop.0+0x4b6/0x8a0",
            "Showing all locks held in the system:",
            f"1 lock held by devlink/{pid - 3}:",
            f" #0: taken in {function}+{offset} [mlx5_core]",
        ]
    return "\n".join(lines)


def bug_report(bug: Bug, test: str, run_number: int, log: str, rng: random.Random) -> str:
    """The report a verification engineer files after the CI failure."""
    card = rng.choice(_CARDS)
    titles = {
        BugKind.OFF_BY_ONE: "KASAN slab-out-of-bounds read in mlx5_core",
        BugKind.IGNORED_ERROR: "NULL pointer crash in mlx5_core after a firmware command error",
        BugKind.MEMORY_LEAK: "kmemleak reports a leak in mlx5_core",
        BugKind.MISSING_UNLOCK: "Hung task in mlx5_core, a lock is never released",
    }
    return (
        f"{titles[bug.kind]}\n\n"
        f"Nightly CI run #{run_number} failed on a {card}. The failing test is {test}.\n"
        "This test used to pass, so this looks like a regression.\n"
        "It fails on every run now.\n\n"
        f"Log:\n{log}\n"
    )
