/* SPDX-License-Identifier: MIT */
#ifndef __NVKM_PWR_OS_H__
#define __NVKM_PWR_OS_H__

/* Process names */
#define PROC_KERN 0x52544e49
#define PROC_IDLE 0x454c4449
#define PROC_HOST 0x54534f48
#define PROC_MEMX 0x584d454d
#define PROC_PERF 0x46524550
#define PROC_I2C_ 0x5f433249
#define PROC_TEST 0x54534554

/* KERN: message identifiers */
#define KMSG_FIFO   0x00000000
#define KMSG_ALARM  0x00000001

/* MEMX: message identifiers */
#define MEMX_MSG_INFO 0
#define MEMX_MSG_EXEC 1

/* MEMX: info types */
#define MEMX_INFO_DATA   0
#define MEMX_INFO_TRAIN  1
#define MEMX_INFO_STATUS 2	/* the exec record: memx_status .. memx_record_tail */

/* MEMX: script opcode definitions */
#define MEMX_ENTER  1
#define MEMX_LEAVE  2
#define MEMX_WR32   3
#define MEMX_WAIT   4
#define MEMX_DELAY  5
#define MEMX_VBLANK 6
#define MEMX_TRAIN  7
#define MEMX_WAITR  8	/* a required WAIT: a timeout before COMMIT runs the tail */
#define MEMX_COMMIT 9	/* the commit point: from here on, no way back to the entry state */
#define MEMX_ABORT  10	/* end of the normal path; the ops after it are the abort tail */

/* MEMX: exec status, the low 16 bits of the EXEC reply's data1 (the high 16 bits
 * carry the first timed-out WAIT/WAITR packet's byte offset from the script head) */
#define MEMX_STATUS_TIMEOUT   0x0001	/* a WAIT or WAITR timed out; the first is recorded */
#define MEMX_STATUS_ABORTED   0x0002	/* a WAITR timed out before COMMIT: the tail ran */
#define MEMX_STATUS_LATE_FAIL 0x0004	/* a WAITR timed out after COMMIT */
#define MEMX_STATUS_COMMITTED 0x0008	/* COMMIT was reached */
#define MEMX_STATUS_NO_TAIL   0x0010	/* ABORTED, but the script has no ABORT mark: stopped */
#define MEMX_STATUS_TAIL_FAIL 0x0020	/* a WAITR in the tail timed out */
#define MEMX_STATUS_BAD_OP    0x0040	/* an opcode outside the table: stopped */
#define MEMX_STATUS_FB_PAUSED 0x0080	/* NV_PPWR_OUTPUT still had FB_PAUSE set when the reply was sent */
/* bits 8-15 of every EXEC reply's data1: the reply format's version (2). nouveau's image sends the raw
 * NV_PPWR_INPUT in data1, so a reader identifies the image by its hash and uses this as a cross-check */
#define MEMX_REPLY_V2         0x0200

/* I2C_: message identifiers */
#define I2C__MSG_RD08 0
#define I2C__MSG_WR08 1

#define I2C__MSG_DATA0_PORT 24:31
#define I2C__MSG_DATA0_ADDR 14:23

#define I2C__MSG_DATA0_RD08_PORT I2C__MSG_DATA0_PORT
#define I2C__MSG_DATA0_RD08_ADDR I2C__MSG_DATA0_ADDR
#define I2C__MSG_DATA0_RD08_REG 0:7
#define I2C__MSG_DATA1_RD08_VAL 0:7

#define I2C__MSG_DATA0_WR08_PORT I2C__MSG_DATA0_PORT
#define I2C__MSG_DATA0_WR08_ADDR I2C__MSG_DATA0_ADDR
#define I2C__MSG_DATA0_WR08_SYNC 8:8
#define I2C__MSG_DATA0_WR08_REG 0:7
#define I2C__MSG_DATA1_WR08_VAL 0:7

#endif
