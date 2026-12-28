; DWORD trap_read(void *buffer, DWORD size), and the same for writing.
; Numbers: IHU_AGENT_READ and IHU_AGENT_WRITE in volvo_ihu.h
        AREA |.text|, CODE, READONLY
        EXPORT trap_read
        EXPORT trap_write
trap_read
        movw    r12, #0xf003
        mcr     p15, 7, r12, c15, c12, 7
        bx      lr
trap_write
        movw    r12, #0xf004
        mcr     p15, 7, r12, c15, c12, 7
        bx      lr
        END
