; The end of eglSwapBuffers inside Windows CE, see write_swap() in volvo_ihu_gl.c
; build.py puts the words of the code into QEMU, which adds the table of function
; addresses and the name after them.
        AREA |.text|, CODE, READONLY
start
        movw    r12, #0                 ; replaced by the number of the call
        mcr     p15, 7, r12, c15, c12, 7
        cmp     r1, #0                  ; the buffer to show next
        bxeq    lr
        stmfd   sp!, {r0, r1, r4, r5, r6, lr}
        sub     sp, sp, #24
        mov     r6, #0
        add     r5, pc, #table - (. + 8)
        add     r0, r5, #12             ; CreateFileW
        mov     r1, #0xc0000000
        mov     r2, #0
        mov     r3, #0
        mov     r4, #3
        str     r4, [sp]
        mov     r4, #0x80
        str     r4, [sp, #4]
        str     r6, [sp, #8]
        ldr     r12, [r5]
        blx     r12
        cmn     r0, #1
        beq     out
        mov     r4, r0
        mov     r1, #0x80000000         ; DeviceIoControl
        orr     r1, r1, #0xa4
        add     r2, sp, #28
        mov     r3, #4
        str     r6, [sp]
        str     r6, [sp, #4]
        add     r12, sp, #16
        str     r12, [sp, #8]
        str     r6, [sp, #12]
        ldr     r12, [r5, #4]
        blx     r12
        mov     r0, r4                  ; CloseHandle
        ldr     r12, [r5, #8]
        blx     r12
out
        add     sp, sp, #24
        ldmfd   sp!, {r0, r1, r4, r5, r6, pc}
table
        END
