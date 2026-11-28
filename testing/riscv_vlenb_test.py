#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host regression test for the actual examine_vlenb() implementation.

Run with Python 3 and a native C compiler; use --cc gcc to select GCC.

The test compiles the production function with a simulated register-access
layer. No target, JTAG adapter, or additional Python package is needed.
"""

import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile


PREAMBLE = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <limits.h>
#include <inttypes.h>

typedef uint64_t riscv_reg_t;
struct riscv_info { unsigned int vlenb; };
struct target { struct riscv_info *arch_info; };
#define RISCV_INFO(name) struct riscv_info *name = target->arch_info
#define ERROR_OK 0
#define ERROR_FAIL -1
#define GDB_REGNO_MSTATUS 0x300
#define GDB_REGNO_VLENB 0xc22
#define LOG_TARGET_WARNING(...) ((void)0)
#define LOG_TARGET_INFO(...) ((void)0)

static riscv_reg_t reported_vlenb;
static bool has_v_extension;
static bool vlenb_exists;
static int read_result;
static int existence_result;
static unsigned int existence_updates;

static int init_cache_entry(struct target *target, unsigned int regno)
{
    (void)target;
    assert(regno == GDB_REGNO_MSTATUS);
    return ERROR_OK;
}

static int assume_reg_exist(struct target *target, unsigned int regno)
{
    (void)target;
    assert(regno == GDB_REGNO_VLENB);
    vlenb_exists = true;
    return ERROR_OK;
}

static int riscv_reg_get(struct target *target, riscv_reg_t *value, unsigned int regno)
{
    (void)target;
    assert(regno == GDB_REGNO_VLENB);
    *value = reported_vlenb;
    return read_result;
}

static bool riscv_supports_extension(struct target *target, char extension)
{
    (void)target;
    assert(extension == 'V');
    return has_v_extension;
}

static int riscv_reg_impl_set_exist(struct target *target, unsigned int regno, bool exists)
{
    (void)target;
    assert(regno == GDB_REGNO_VLENB);
    vlenb_exists = exists;
    ++existence_updates;
    return existence_result;
}
'''

CASES = r'''
static unsigned int cases;
static unsigned int failures;

static void run_case(riscv_reg_t value, bool v_extension, int read_status,
        bool expected_vector_support, int removal_status)
{
    /* Exercise rejection even if an earlier examination detected vectors. */
    struct riscv_info info = { .vlenb = 64 };
    struct target target = { .arch_info = &info };
    reported_vlenb = value;
    has_v_extension = v_extension;
    read_result = read_status;
    existence_result = removal_status;
    existence_updates = 0;
    vlenb_exists = false;

    int result = examine_vlenb(&target);
    int expected_result = expected_vector_support ? ERROR_OK : removal_status;
    ++cases;
    if (result != expected_result || vlenb_exists != expected_vector_support ||
            info.vlenb != (expected_vector_support ? value : 0) ||
            existence_updates != (expected_vector_support ? 0u : 1u)) {
        fprintf(stderr, "FAIL vlenb=0x%" PRIx64 " V=%d read=%d: "
                "result=%d cached=%u exists=%d removals=%u\n",
                value, v_extension, read_status, result, info.vlenb,
                vlenb_exists, existence_updates);
        ++failures;
    }
}

int main(void)
{
    /* Accept valid lengths with V set, and for Zve targets with V clear. */
    for (unsigned int v = 0; v < 2; ++v) {
        for (riscv_reg_t value = 1; value <= 8192; value <<= 1)
            run_case(value, v != 0, ERROR_OK, true, ERROR_OK);

        static const riscv_reg_t invalid[] = {
            0, 3, 12, 15, 17, 0x1a00, 0x1a80, 8191, 8193, 16384,
            UINT32_MAX, UINT64_MAX
        };
        for (unsigned int i = 0; i < sizeof(invalid) / sizeof(invalid[0]); ++i)
            run_case(invalid[i], v != 0, ERROR_OK, false, ERROR_OK);

        run_case(16, v != 0, ERROR_FAIL, false, ERROR_OK);
    }
    /* Propagate a failure to update register existence. */
    run_case(0x1a00, false, ERROR_OK, false, -7);
    printf("%u vlenb cases: %u failure(s)\n", cases, failures);
    return failures ? 1 : 0;
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cc", default=os.environ.get("CC", "cc"))
    parser.add_argument("--source", type=Path, default=(
        Path(__file__).resolve().parents[1] / "src/target/riscv/riscv-013_reg.c"
    ))
    args = parser.parse_args()
    source = args.source.read_text(encoding="utf-8")
    match = re.search(
        r"^static int examine_vlenb\(struct target \*target\)\n\{.*?^\}",
        source, re.MULTILINE | re.DOTALL,
    )
    if match is None:
        parser.error("Could not locate examine_vlenb() in " + str(args.source))
    with tempfile.TemporaryDirectory(prefix="openocd-vlenb-") as directory:
        directory = Path(directory)
        harness = directory / "vlenb_test.c"
        executable = directory / ("vlenb_test.exe" if os.name == "nt" else "vlenb_test")
        harness.write_text(PREAMBLE + match.group(0) + CASES, encoding="utf-8")
        subprocess.run([
            args.cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
            str(harness), "-o", str(executable),
        ], check=True)
        return subprocess.run([str(executable)], check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
