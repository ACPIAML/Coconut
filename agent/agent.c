/*
 * The program that Coconut starts inside Windows CE.
 *
 * It copies files, starts programs and reports what they print, how they end
 * and why they crash. The other end is frontend/coconut/agent.py. It talks to
 * the emulator with two instructions, see trap.s and volvo_ihu_agent.c.
 *
 * Request:  u32 size, u32 id, u32 operation, data. The size is that of the data
 * Answer:   u32 size, u32 id, u32 error (as GetLastError), data
 * Event:    u32 size, u32 0, u32 event, data
 * Strings are UTF-16, with their length in characters as u32 before them.
 */
#include <windows.h>
#include <tlhelp32.h>

#define VERSION     1

enum { OP_HELLO = 1, OP_WRITE, OP_READ, OP_LIST, OP_MKDIR, OP_DELETE, OP_RUN,
       OP_KILL, OP_PROCESSES, OP_SHARED };
enum { EV_HELLO = 1, EV_EXIT, EV_DEBUG, EV_CRASH, EV_OUTPUT };

#define MAX_REQUEST (256 * 1024)
#define RUN_DEBUG   1

/* In coredll, but not in the public headers */
extern BOOL GetStdioPathW(DWORD id, WCHAR *path, DWORD *length);
extern BOOL SetStdioPathW(DWORD id, const WCHAR *path);

extern DWORD trap_read(void *buffer, DWORD size);
extern DWORD trap_write(const void *buffer, DWORD size);

typedef struct { BYTE *data; DWORD used, room; } Out;
typedef struct { const BYTE *data; DWORD left; BOOL bad; } In;

static CRITICAL_SECTION output_lock;

/* Transport */

static void receive(void *buffer, DWORD size)
{
    BYTE *p = buffer;

    while (size) {
        DWORD n = trap_read(p, size);

        if (!n) {
            Sleep(10);
        }
        p += n;
        size -= n;
    }
}

static void transmit(const void *buffer, DWORD size)
{
    const BYTE *p = buffer;

    while (size) {
        DWORD n = trap_write(p, size);

        if (!n) {
            Sleep(1);
        }
        p += n;
        size -= n;
    }
}

static void answer(DWORD id, DWORD code, const void *data, DWORD size)
{
    DWORD head[3];

    head[0] = size;
    head[1] = id;
    head[2] = code;
    EnterCriticalSection(&output_lock);
    transmit(head, sizeof(head));
    transmit(data, size);
    LeaveCriticalSection(&output_lock);
}

/* Data of messages */

static void put(Out *o, const void *data, DWORD size)
{
    if (o->used + size > o->room) {
        DWORD room = (o->used + size) * 2;
        BYTE *p = LocalAlloc(LMEM_FIXED, room);

        if (!p) {
            return;
        }
        memcpy(p, o->data, o->used);
        LocalFree(o->data);
        o->data = p;
        o->room = room;
    }
    memcpy(o->data + o->used, data, size);
    o->used += size;
}

static void put_u32(Out *o, DWORD value)
{
    put(o, &value, 4);
}

static void put_text(Out *o, const WCHAR *text)
{
    DWORD n = wcslen(text);

    put_u32(o, n);
    put(o, text, n * 2);
}

static void event(DWORD kind, Out *o)
{
    answer(0, kind, o->data, o->used);
    LocalFree(o->data);
}

static DWORD get_u32(In *in)
{
    DWORD value = 0;

    if (in->left < 4) {
        in->bad = TRUE;
        return 0;
    }
    memcpy(&value, in->data, 4);
    in->data += 4;
    in->left -= 4;
    return value;
}

/* A copy, to be freed with LocalFree() */
static WCHAR *get_text(In *in)
{
    DWORD n = get_u32(in);
    WCHAR *text;

    if (n > in->left / 2) {
        in->bad = TRUE;
        n = 0;
    }
    text = LocalAlloc(LMEM_FIXED, (n + 1) * 2);
    if (text) {
        memcpy(text, in->data, n * 2);
        text[n] = 0;
        in->data += n * 2;
        in->left -= n * 2;
    } else {
        in->bad = TRUE;
    }
    return text;
}

/* Programs */

typedef struct {
    DWORD id, flags;
    WCHAR *path, *arguments, *output;
} Run;

/* Send what the program has written to its standard output */
static void send_output(HANDLE file, DWORD pid)
{
    BYTE buffer[1024];
    DWORD n;

    while (file != INVALID_HANDLE_VALUE &&
           ReadFile(file, buffer, sizeof(buffer), &n, NULL) && n) {
        Out o = { 0 };

        put_u32(&o, pid);
        put(&o, buffer, n);
        event(EV_OUTPUT, &o);
    }
}

static void debug_string(HANDLE process, DEBUG_EVENT *e)
{
    OUTPUT_DEBUG_STRING_INFO *s = &e->u.DebugString;
    WCHAR text[1025];
    DWORD size = s->nDebugStringLength, n = 0;
    Out o = { 0 };

    if (s->fUnicode) {
        size *= 2;
    }
    size = min(size, sizeof(text) - 2);
    memset(text, 0, sizeof(text));
    ReadProcessMemory(process, s->lpDebugStringData, text, size, &n);
    if (!s->fUnicode) {
        char narrow[1025];

        memset(narrow, 0, sizeof(narrow));
        memcpy(narrow, text, min(n, 1024));
        memset(text, 0, sizeof(text));
        MultiByteToWideChar(CP_ACP, 0, narrow, -1, text, 1024);
    }
    put_u32(&o, e->dwProcessId);
    put_text(&o, text);
    event(EV_DEBUG, &o);
}

static void crash(DEBUG_EVENT *e, DWORD base)
{
    EXCEPTION_RECORD *r = &e->u.Exception.ExceptionRecord;
    Out o = { 0 };

    put_u32(&o, e->dwProcessId);
    put_u32(&o, r->ExceptionCode);
    put_u32(&o, (DWORD)r->ExceptionAddress);
    put_u32(&o, base);
    put_u32(&o, r->NumberParameters > 1 ? r->ExceptionInformation[1] : 0);
    event(EV_CRASH, &o);
}

static DWORD WINAPI run_thread(void *parameter)
{
    Run *run = parameter;
    PROCESS_INFORMATION pi = { 0 };
    WCHAR old[MAX_PATH] = L"";
    DWORD length = MAX_PATH, code = 0, base = 0, error = 0;
    HANDLE output = INVALID_HANDLE_VALUE;
    Out o = { 0 };
    BOOL ok, redirected;

    /* A program inherits the standard output of the one that starts it */
    EnterCriticalSection(&output_lock);
    GetStdioPathW(1, old, &length);
    DeleteFile(run->output);
    redirected = SetStdioPathW(1, run->output);
    SetStdioPathW(2, run->output);
    ok = CreateProcess(run->path, run->arguments, NULL, NULL, FALSE,
                       run->flags & RUN_DEBUG ? DEBUG_ONLY_THIS_PROCESS : 0,
                       NULL, NULL, NULL, &pi);
    if (!ok) {
        error = GetLastError();
        error = error ? error : ERROR_GEN_FAILURE;
    }
    SetStdioPathW(1, old[0] ? old : NULL);
    SetStdioPathW(2, old[0] ? old : NULL);
    LeaveCriticalSection(&output_lock);

    put_u32(&o, pi.dwProcessId);
    answer(run->id, error, o.data, o.used);
    LocalFree(o.data);
    if (!ok) {
        goto out;
    }
    while (TRUE) {
        DEBUG_EVENT e;

        if (output == INVALID_HANDLE_VALUE && redirected) {
            output = CreateFile(run->output, GENERIC_READ,
                                FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                                OPEN_EXISTING, 0, NULL);
        }
        send_output(output, pi.dwProcessId);
        if (!(run->flags & RUN_DEBUG)) {
            if (WaitForSingleObject(pi.hProcess, 50) == WAIT_OBJECT_0) {
                break;
            }
        } else if (WaitForDebugEvent(&e, 50)) {
            DWORD how = DBG_CONTINUE;

            switch (e.dwDebugEventCode) {
            case CREATE_PROCESS_DEBUG_EVENT:
                base = (DWORD)e.u.CreateProcessInfo.lpBaseOfImage;
                break;
            case OUTPUT_DEBUG_STRING_EVENT:
                debug_string(pi.hProcess, &e);
                break;
            case EXCEPTION_DEBUG_EVENT:
                if (e.u.Exception.ExceptionRecord.ExceptionCode !=
                    STATUS_BREAKPOINT) {
                    how = DBG_EXCEPTION_NOT_HANDLED;
                    if (!e.u.Exception.dwFirstChance) {
                        crash(&e, base);
                    }
                }
                break;
            }
            ContinueDebugEvent(e.dwProcessId, e.dwThreadId, how);
            if (e.dwDebugEventCode == EXIT_PROCESS_DEBUG_EVENT) {
                code = e.u.ExitProcess.dwExitCode;
                break;
            }
        } else if (WaitForSingleObject(pi.hProcess, 0) == WAIT_OBJECT_0) {
            break;
        }
    }
    if (!(run->flags & RUN_DEBUG)) {
        GetExitCodeProcess(pi.hProcess, &code);
    }
    send_output(output, pi.dwProcessId);
    if (output != INVALID_HANDLE_VALUE) {
        CloseHandle(output);
    }
    memset(&o, 0, sizeof(o));
    put_u32(&o, pi.dwProcessId);
    put_u32(&o, code);
    event(EV_EXIT, &o);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
out:
    DeleteFile(run->output);
    LocalFree(run->path);
    LocalFree(run->arguments);
    LocalFree(run->output);
    LocalFree(run);
    return 0;
}

static DWORD list_processes(Out *o)
{
    HMODULE lib = LoadLibrary(L"toolhelp.dll");
    HANDLE (WINAPI *create)(DWORD, DWORD);
    BOOL (WINAPI *first)(HANDLE, PROCESSENTRY32 *);
    BOOL (WINAPI *next)(HANDLE, PROCESSENTRY32 *);
    BOOL (WINAPI *close)(HANDLE);
    PROCESSENTRY32 entry;
    HANDLE shot;
    BOOL more;

    if (!lib) {
        return GetLastError();
    }
    create = (void *)GetProcAddress(lib, L"CreateToolhelp32Snapshot");
    first = (void *)GetProcAddress(lib, L"Process32First");
    next = (void *)GetProcAddress(lib, L"Process32Next");
    close = (void *)GetProcAddress(lib, L"CloseToolhelp32Snapshot");
    if (!create || !first || !next || !close) {
        return ERROR_PROC_NOT_FOUND;
    }
    shot = create(TH32CS_SNAPPROCESS | TH32CS_SNAPNOHEAPS, 0);
    if (shot == INVALID_HANDLE_VALUE) {
        return GetLastError();
    }
    entry.dwSize = sizeof(entry);
    for (more = first(shot, &entry); more; more = next(shot, &entry)) {
        put_u32(o, entry.th32ProcessID);
        put_u32(o, entry.cntThreads);
        put_text(o, entry.szExeFile);
    }
    close(shot);
    return 0;
}

/* Files */

static DWORD write_file(In *in, const WCHAR *path)
{
    DWORD offset = get_u32(in), n, error = 0;
    HANDLE file;

    if (in->bad) {
        return ERROR_INVALID_DATA;
    }
    file = CreateFile(path, GENERIC_WRITE, 0, NULL,
                      offset ? OPEN_EXISTING : CREATE_ALWAYS,
                      FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        return GetLastError();
    }
    SetFilePointer(file, offset, NULL, FILE_BEGIN);
    if (!WriteFile(file, in->data, in->left, &n, NULL)) {
        error = GetLastError();
    } else if (n != in->left) {
        error = ERROR_DISK_FULL;
    }
    CloseHandle(file);
    return error;
}

static DWORD read_file(In *in, const WCHAR *path, Out *o)
{
    DWORD offset = get_u32(in), size = get_u32(in), n = 0, error = 0;
    HANDLE file = CreateFile(path, GENERIC_READ,
                             FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                             OPEN_EXISTING, 0, NULL);

    if (file == INVALID_HANDLE_VALUE) {
        return GetLastError();
    }
    size = min(size, MAX_REQUEST);
    o->data = LocalAlloc(LMEM_FIXED, size + 1);
    o->room = size + 1;
    SetFilePointer(file, offset, NULL, FILE_BEGIN);
    if (!o->data) {
        error = ERROR_OUTOFMEMORY;
    } else if (!ReadFile(file, o->data, size, &n, NULL)) {
        error = GetLastError();
    }
    o->used = n;
    CloseHandle(file);
    return error;
}

static DWORD list_folder(const WCHAR *pattern, Out *o)
{
    WIN32_FIND_DATA found;
    HANDLE search = FindFirstFile(pattern, &found);

    if (search == INVALID_HANDLE_VALUE) {
        DWORD error = GetLastError();

        return error == ERROR_NO_MORE_FILES ? 0 : error;
    }
    do {
        put_u32(o, found.dwFileAttributes);
        put_u32(o, found.nFileSizeLow);
        put_text(o, found.cFileName);
    } while (FindNextFile(search, &found));
    FindClose(search);
    return 0;
}

/* Shared memory of the IHU's programs, with the mutex they use for it */

static DWORD shared_memory(In *in, const WCHAR *name, Out *o)
{
    WCHAR *lock_name = get_text(in);
    DWORD offset = get_u32(in), size = get_u32(in), error = 0;
    HANDLE lock = NULL, map = NULL;
    BYTE *memory = NULL;

    if (in->bad || in->left > size || size > MAX_REQUEST) {
        LocalFree(lock_name);
        return ERROR_INVALID_DATA;
    }
    lock = CreateMutex(NULL, FALSE, lock_name);
    LocalFree(lock_name);
    if (!lock) {
        return GetLastError();
    }
    if (WaitForSingleObject(lock, 1000) != WAIT_OBJECT_0) {
        CloseHandle(lock);
        return ERROR_BUSY;
    }
    /* Making it is up to them. They hold the mutex to do that */
    map = CreateFileMapping(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0,
                            0x100, name);
    if (!map) {
        error = GetLastError();
    } else if (GetLastError() != ERROR_ALREADY_EXISTS) {
        error = ERROR_FILE_NOT_FOUND;
    } else {
        memory = MapViewOfFile(map, FILE_MAP_WRITE, 0, 0, 0);
        error = memory ? 0 : GetLastError();
    }
    if (memory) {
        put(o, memory + offset, size);
        memcpy(memory + offset, in->data, in->left);
        UnmapViewOfFile(memory);
    }
    if (map) {
        CloseHandle(map);
    }
    ReleaseMutex(lock);
    CloseHandle(lock);
    return error;
}

static DWORD last_error(BOOL ok)
{
    return ok ? 0 : GetLastError();
}

static DWORD handle(DWORD id, DWORD op, In *in, Out *o, BOOL *later)
{
    WCHAR *path;
    DWORD error = ERROR_INVALID_FUNCTION, attributes;

    if (op == OP_HELLO) {
        put_u32(o, VERSION);
        return 0;
    }
    if (op == OP_PROCESSES) {
        return list_processes(o);
    }
    if (op == OP_KILL) {
        HANDLE process = OpenProcess(PROCESS_TERMINATE, FALSE, get_u32(in));

        if (!process) {
            return GetLastError();
        }
        error = last_error(TerminateProcess(process, 1));
        CloseHandle(process);
        return error;
    }
    path = get_text(in);
    if (in->bad) {
        LocalFree(path);
        return ERROR_INVALID_DATA;
    }
    switch (op) {
    case OP_WRITE:
        error = write_file(in, path);
        break;
    case OP_READ:
        error = read_file(in, path, o);
        break;
    case OP_LIST:
        error = list_folder(path, o);
        break;
    case OP_SHARED:
        error = shared_memory(in, path, o);
        break;
    case OP_MKDIR:
        attributes = GetFileAttributes(path);
        error = attributes != 0xffffffff &&
                (attributes & FILE_ATTRIBUTE_DIRECTORY) ?
                0 : last_error(CreateDirectory(path, NULL));
        break;
    case OP_DELETE:
        attributes = GetFileAttributes(path);
        error = last_error(attributes != 0xffffffff &&
                           (attributes & FILE_ATTRIBUTE_DIRECTORY) ?
                           RemoveDirectory(path) : DeleteFile(path));
        break;
    case OP_RUN: {
        Run *run = LocalAlloc(LMEM_FIXED | LMEM_ZEROINIT, sizeof(*run));
        HANDLE thread;

        if (!run) {
            error = ERROR_OUTOFMEMORY;
            break;
        }
        run->id = id;
        run->path = path;
        run->flags = get_u32(in);
        run->arguments = get_text(in);
        run->output = get_text(in);
        /* Only the thread that starts a program can debug it */
        thread = in->bad ? NULL : CreateThread(NULL, 0, run_thread, run, 0,
                                               NULL);
        if (thread) {
            CloseHandle(thread);
            *later = TRUE;
            return 0;
        }
        error = in->bad ? ERROR_INVALID_DATA : GetLastError();
        LocalFree(run->arguments);
        LocalFree(run->output);
        LocalFree(run);
        break;
    }
    }
    LocalFree(path);
    return error;
}

int WINAPI entry(HINSTANCE instance, HINSTANCE previous, WCHAR *line, int show)
{
    BYTE *request = LocalAlloc(LMEM_FIXED, MAX_REQUEST + 4096);
    Out hello = { 0 };

    InitializeCriticalSection(&output_lock);
    if (!request) {
        return 1;
    }
    put_u32(&hello, VERSION);
    event(EV_HELLO, &hello);
    while (TRUE) {
        DWORD head[3], error;
        In in = { 0 };
        Out o = { 0 };
        BOOL later = FALSE;

        receive(head, sizeof(head));
        if (head[0] > MAX_REQUEST + 4096) {
            return 2;           /* Out of step: nothing sensible can follow */
        }
        receive(request, head[0]);
        in.data = request;
        in.left = head[0];
        error = handle(head[1], head[2], &in, &o, &later);
        if (!later) {
            answer(head[1], error, o.data, o.used);
        }
        LocalFree(o.data);
    }
}
