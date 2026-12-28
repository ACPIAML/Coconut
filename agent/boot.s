; Start of the program inside Windows CE, see volvo_ihu_agent.c
; build.py puts the words of the code into QEMU, which adds the table of function
; addresses and the path after them.
        AREA |.text|, CODE, READONLY

        MACRO
        TRAP $n
        movw    r12, #$n
        mcr     p15, 7, r12, c15, c12, 7
        MEND
start
        stmfd   sp!, {r0-r8, lr}
        sub     sp, sp, #0x440
        TRAP    0xf000
        cmp     r0, #0
        beq     out
        mov     r8, #0
        add     r7, pc, #table - (. + 8)
        add     r6, r7, #16             ; path
        mov     r0, r6                  ; CreateFileW
        mov     r1, #0x40000000
        mov     r2, #0
        mov     r3, #0
        mov     r5, #2
        str     r5, [sp]
        mov     r5, #0x80
        str     r5, [sp, #4]
        str     r2, [sp, #8]
        ldr     r12, [r7]
        blx     r12
        mov     r4, r0
        cmn     r0, #1
        moveq   r0, #0
        beq     report
copy
        add     r0, sp, #0x40
        mov     r1, #0x400
        TRAP    0xf001
        cmp     r0, #0
        beq     copied
        mov     r2, r0                  ; WriteFile
        add     r1, sp, #0x40
        add     r3, sp, #0x20
        str     r8, [sp]
        mov     r0, r4
        ldr     r12, [r7, #4]
        blx     r12
        b       copy
copied
        mov     r0, r4                  ; CloseHandle
        ldr     r12, [r7, #8]
        blx     r12
        mov     r0, r6                  ; CreateProcessW
        mov     r1, #0
        mov     r2, #0
        mov     r3, #0
        str     r8, [sp]
        str     r8, [sp, #4]
        str     r8, [sp, #8]
        str     r8, [sp, #12]
        str     r8, [sp, #16]
        add     r5, sp, #0x20
        str     r5, [sp, #20]
        ldr     r12, [r7, #12]
        blx     r12
report
        TRAP    0xf002
out
        add     sp, sp, #0x440
        ldmfd   sp!, {r0-r8, lr}
        TRAP    0                       ; replaced by the number of the hooked call
        bx      lr
table
        END
