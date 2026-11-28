#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host regression tests for RISC-V register discovery and the Nios V/g profile.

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
#include "riscv_niosv.h"

typedef uint64_t riscv_reg_t;
struct riscv_info { unsigned int vlenb; unsigned int xlen; riscv_reg_t misa; };
struct riscv_private_config { enum riscv_target_profile target_profile; bool detect_misa; };
struct target { struct riscv_info *arch_info; struct riscv_private_config *private_config; };
#define RISCV_INFO(name) struct riscv_info *name = target->arch_info
#define ERROR_OK 0
#define ERROR_FAIL -1
#define ERROR_TIMEOUT_REACHED -2
#define AC_ACCESS_REGISTER_TRANSFER 1
#define LOG_TARGET_ERROR(...) ((void)0)
#define LOG_TARGET_WARNING(...) ((void)0)
#define LOG_TARGET_INFO(...) ((void)0)

static riscv_reg_t reported_vlenb;
static bool has_v_extension;
static bool vlenb_exists;
static int read_result;
static int existence_result;
static unsigned int existence_updates;
static unsigned int reads, raw_reads, wide_probes, misa_writes, metadata_updates;
static riscv_reg_t reported_misa, verified_misa;
static bool mtopi_exists, mtopei_exists;
static struct riscv_private_config generic_config = { .detect_misa = true };

static struct riscv_private_config *riscv_private_config(struct target *target)
{
    return target->private_config ? target->private_config : &generic_config;
}

static uint32_t riscv013_access_register_command(struct target *target,
        unsigned int regno, unsigned int size, unsigned int flags)
{
    (void)target;
    (void)regno;
    (void)flags;
    assert(size == 64);
    ++wide_probes;
    return 0;
}

static int riscv013_execute_abstract_command(struct target *target,
        uint32_t command, unsigned int *cmderr)
{
    (void)target;
    (void)command;
    *cmderr = 0;
    return ERROR_FAIL;
}

static int riscv013_get_register(struct target *target, riscv_reg_t *value, unsigned int regno)
{
    (void)target;
    assert(regno == GDB_REGNO_MISA);
    ++raw_reads;
    *value = verified_misa;
    return read_result;
}

static int check_misa_mxl(struct target *target, riscv_reg_t misa)
{
    (void)target;
    (void)misa;
    return ERROR_OK;
}

static int misa_detect_extensions(struct target *target, riscv_reg_t *misa)
{
    (void)target;
    (void)misa;
    ++misa_writes;
    return ERROR_OK;
}

static int init_cache_entry(struct target *target, unsigned int regno)
{
    ++metadata_updates;
    bool exists = riscv_niosv_g_reg_exists(regno, false);
    if (regno == GDB_REGNO_VLENB)
        vlenb_exists = exists;
    else if (regno == GDB_REGNO_MTOPI)
        mtopi_exists = exists;
    else if (regno == GDB_REGNO_MTOPEI)
        mtopei_exists = exists;
    else
        assert(regno == GDB_REGNO_MSTATUS || regno == GDB_REGNO_MISA);
    (void)target;
    return ERROR_OK;
}

static int assume_reg_exist(struct target *target, unsigned int regno)
{
    (void)target;
    if (regno == GDB_REGNO_VLENB)
        vlenb_exists = true;
    else
        assert(regno == GDB_REGNO_MTOPI || regno == GDB_REGNO_MTOPEI);
    return ERROR_OK;
}

static int riscv_reg_get(struct target *target, riscv_reg_t *value, unsigned int regno)
{
    (void)target;
    ++reads;
    if (regno == GDB_REGNO_MISA)
        *value = reported_misa;
    else {
        assert(regno == GDB_REGNO_VLENB);
        *value = reported_vlenb;
    }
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
    if (regno == GDB_REGNO_VLENB)
        vlenb_exists = exists;
    else
        assert(regno == GDB_REGNO_MTOPI || regno == GDB_REGNO_MTOPEI);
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

static void test_niosv_profile(void)
{
    struct riscv_info info = { .vlenb = 64 };
    struct riscv_private_config config = {
        .target_profile = RISCV_TARGET_PROFILE_NIOSV_G, .detect_misa = true
    };
    struct target target = { .arch_info = &info, .private_config = &config };
    reads = raw_reads = wide_probes = misa_writes = metadata_updates = 0;
    vlenb_exists = mtopi_exists = mtopei_exists = true;
    read_result = ERROR_OK;

    assert(examine_xlen(&target) == ERROR_OK && info.xlen == 32);
    assert(wide_probes == 0);
    assert(examine_vlenb(&target) == ERROR_OK && info.vlenb == 0 && !vlenb_exists);
    assert(examine_mtopi(&target) == ERROR_OK && !mtopi_exists && !mtopei_exists);
    assert(reads == 0 && raw_reads == 0 && metadata_updates == 3);

    reported_misa = verified_misa = UINT64_C(0x40001100);
    assert(examine_misa(&target) == ERROR_OK && info.misa == reported_misa);
    assert(reads == 1 && raw_reads == 1 && misa_writes == 0);
    reported_misa = verified_misa = UINT64_C(0x40001120);
    assert(examine_misa(&target) == ERROR_OK && info.misa == reported_misa);

    static const riscv_reg_t invalid_misa[] = {
        0, UINT64_C(0x40001110), UINT64_C(0x40201100),
        UINT64_C(0x40001108), UINT64_C(0x40001104),
        UINT64_C(0x8000000000001100), UINT64_MAX
    };
    for (unsigned int i = 0; i < sizeof(invalid_misa) / sizeof(invalid_misa[0]); ++i) {
        reported_misa = verified_misa = invalid_misa[i];
        assert(examine_misa(&target) == ERROR_FAIL);
    }
    reported_misa = UINT64_C(0x40001100);
    verified_misa = UINT64_C(0x40001110);
    assert(examine_misa(&target) == ERROR_FAIL);
    assert(misa_writes == 0);
    read_result = -9;
    assert(examine_misa(&target) == -9);
    read_result = ERROR_OK;

    /* The generic profile retains its existing detection path. */
    target.private_config = &generic_config;
    assert(examine_xlen(&target) == ERROR_OK && info.xlen == 32 && wide_probes == 1);
    assert(examine_misa(&target) == ERROR_OK && misa_writes == 1);

    static const unsigned int base_csrs[] = {
        0x300, 0x301, 0x304, 0x305, 0x340, 0x341, 0x342, 0x343, 0x344,
        0x7a0, 0x7a1, 0x7a2, 0x7a4, 0x7b0, 0x7b1, 0xf11, 0xf12, 0xf13, 0xf14
    };
    for (unsigned int fpu = 0; fpu < 2; ++fpu) {
        unsigned int count = 0;
        for (unsigned int csr = 0; csr < 4096; ++csr) {
            bool expected = fpu && csr >= 1 && csr <= 3;
            for (unsigned int i = 0; i < sizeof(base_csrs) / sizeof(base_csrs[0]); ++i)
                expected |= csr == base_csrs[i];
            assert(riscv_niosv_g_reg_exists(GDB_REGNO_CSR0 + csr, fpu != 0) == expected);
        }
        for (unsigned int reg = 0; reg < GDB_REGNO_COUNT; ++reg)
            count += riscv_niosv_g_reg_exists(reg, fpu != 0);
        assert(count == (fpu ? 88u : 53u));
        for (unsigned int reg = 0; reg <= GDB_REGNO_PC; ++reg)
            assert(riscv_niosv_g_reg_exists(reg, fpu != 0));
        for (unsigned int reg = GDB_REGNO_V0; reg <= GDB_REGNO_V31; ++reg)
            assert(!riscv_niosv_g_reg_exists(reg, fpu != 0));
    }
    assert(riscv_niosv_g_reg_exists(GDB_REGNO_COUNT, false));
    puts("Nios V/g profile: probe avoidance, ISA validation, complete integer registers and CSR/FPU maps passed");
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
    test_niosv_profile();
    return failures ? 1 : 0;
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cc", default=os.environ.get("CC", "cc"))
    parser.add_argument("--source", type=Path, default=(
        Path(__file__).resolve().parents[1] / "src/target/riscv/riscv-013_reg.c"
    ))
    parser.add_argument("--include-dir", type=Path)
    args = parser.parse_args()
    source = args.source.read_text(encoding="utf-8")
    functions = []
    for name in ["examine_xlen", "examine_vlenb", "examine_misa", "examine_mtopi"]:
        match = re.search(
            r"^static int " + name + r"\(struct target \*target\)\n\{.*?^\}",
            source, re.MULTILINE | re.DOTALL,
        )
        if match is None:
            parser.error("Could not locate " + name + "() in " + str(args.source))
        functions.append(match.group(0))
    with tempfile.TemporaryDirectory(prefix="openocd-vlenb-") as directory:
        directory = Path(directory)
        harness = directory / "vlenb_test.c"
        executable = directory / ("vlenb_test.exe" if os.name == "nt" else "vlenb_test")
        harness.write_text(PREAMBLE + "\n".join(functions) + CASES, encoding="utf-8")
        subprocess.run([
            args.cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
            "-I", str(args.source.parent),
            *(["-I", str(args.include_dir)] if args.include_dir else []),
            str(harness), "-o", str(executable),
        ], check=True)
        return subprocess.run([str(executable)], check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
