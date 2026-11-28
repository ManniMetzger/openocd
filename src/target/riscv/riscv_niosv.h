/* SPDX-License-Identifier: GPL-2.0-or-later */

#ifndef OPENOCD_TARGET_RISCV_RISCV_NIOSV_H
#define OPENOCD_TARGET_RISCV_RISCV_NIOSV_H

#include <stdbool.h>
#include <stdint.h>
#include "gdb_regs.h"

enum riscv_target_profile {
	RISCV_TARGET_PROFILE_GENERIC,
	RISCV_TARGET_PROFILE_NIOSV_G,
};

/* RV32IM with the optional single-precision floating-point unit. */
static inline bool riscv_niosv_g_misa_valid(uint64_t misa)
{
	return (misa & ~UINT64_C(0x20)) == UINT64_C(0x40001100);
}

/* Nios V/g CLINT base register map. Optional registers can be exposed
 * explicitly with expose_csrs/expose_custom; do not discover them by probing.
 */
static inline bool riscv_niosv_g_reg_exists(uint32_t regno, bool has_fpu)
{
	if (regno <= GDB_REGNO_XPR31 || regno == GDB_REGNO_PC || regno == GDB_REGNO_PRIV)
		return true;
	if (regno >= GDB_REGNO_FPR0 && regno <= GDB_REGNO_FPR31)
		return has_fpu;
	if (regno >= GDB_REGNO_COUNT)
		return true;
	if (regno < GDB_REGNO_CSR0 || regno > GDB_REGNO_CSR4095)
		return false;

	switch (regno - GDB_REGNO_CSR0) {
	case CSR_FFLAGS:
	case CSR_FRM:
	case CSR_FCSR:
		return has_fpu;
	case CSR_MSTATUS:
	case CSR_MISA:
	case CSR_MIE:
	case CSR_MTVEC:
	case CSR_MSCRATCH:
	case CSR_MEPC:
	case CSR_MCAUSE:
	case CSR_MTVAL:
	case CSR_MIP:
	case CSR_TSELECT:
	case CSR_TDATA1:
	case CSR_TDATA2:
	case CSR_TINFO:
	case CSR_DCSR:
	case CSR_DPC:
	case CSR_MVENDORID:
	case CSR_MARCHID:
	case CSR_MIMPID:
	case CSR_MHARTID:
		return true;
	default:
		return false;
	}
}

#endif /* OPENOCD_TARGET_RISCV_RISCV_NIOSV_H */
