/*
 * Asks QtArbiter for a change: qt-install.exe KIND ID ARCHIVE
 *
 * KIND is 1 to install or update a package, and 2 to remove it.
 * This is the request that the IHU's own updater makes. It is a program of its
 * own because it needs an identity for the IHU's messages between processes.
 * The exit code is 0 if QtArbiter was told, otherwise see the enum below.
 */
#include <windows.h>

enum { BAD_ARGUMENTS = 1, NO_LIBRARIES, NO_FUNCTIONS, NO_IDENTITY, NOT_SENT };

typedef void *(__cdecl *ProcessCtor)(void *, int);
typedef void *(__cdecl *ExternalCtor)(void *, int, int);
typedef void *(__cdecl *StringCtor)(void *, const WCHAR *);
typedef void (__cdecl *ObjectCall)(void *);
typedef BOOL (__cdecl *ProcessCall)(void *);
typedef DWORD (__cdecl *NotifyInstall)(DWORD, void *);

static ULONGLONG process[4], external[0x280 / 8];

static void *find(HMODULE lib, DWORD ordinal)
{
    return (void *)GetProcAddress(lib, (LPCWSTR)ordinal);
}

int WINAPI entry(HINSTANCE instance, HINSTANCE previous, WCHAR *line, int show)
{
    HMODULE standard = LoadLibrary(L"\\Windows\\NStandardLib.dll");
    HMODULE ipi = LoadLibrary(L"\\Windows\\IPILib.dll");
    WCHAR *archive;
    WCHAR kind = line[0];
    ULONGLONG info[2];
    DWORD result;
    ProcessCtor make_process;
    ProcessCall enlist, withdraw;
    ExternalCtor make_external;
    StringCtor make_string;
    ObjectCall end_process, end_external, initialize;
    NotifyInstall notify;

    if ((kind != '1' && kind != '2') || line[1] != ' ') {
        return BAD_ARGUMENTS;
    }
    line += 2;
    archive = line;
    while (*archive && *archive != ' ') {
        archive++;
    }
    if (!*archive) {
        return BAD_ARGUMENTS;
    }
    *archive++ = 0;
    if (!standard || !ipi) {
        return NO_LIBRARIES;
    }
    make_process = (ProcessCtor)find(standard, 97);
    end_process = (ObjectCall)find(standard, 217);
    enlist = (ProcessCall)find(standard, 973);
    withdraw = (ProcessCall)find(standard, 1154);
    make_string = (StringCtor)find(standard, 116);
    make_external = (ExternalCtor)find(ipi, 643);
    end_external = (ObjectCall)find(ipi, 2027);
    initialize = (ObjectCall)find(ipi, 7516);
    notify = (NotifyInstall)find(ipi, 7687);
    if (!make_process || !end_process || !enlist || !withdraw || !make_string ||
        !make_external || !end_external || !initialize || !notify) {
        return NO_FUNCTIONS;
    }
    make_process(process, 0);
    if (!enlist(process)) {
        return NO_IDENTITY;
    }
    make_external(external, 0x8000, 0x2000);
    initialize(external);
    /* A structure that is passed by value. The function frees the strings */
    make_string(&info[0], line);
    make_string(&info[1], archive);
    result = notify(kind - '0', info);
    end_external(external);
    withdraw(process);
    end_process(process);
    return result ? NOT_SENT : 0;
}
