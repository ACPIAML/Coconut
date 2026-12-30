/*
 * Decodes a video with the IHU's own decoder: video-test.exe FILE WIDTH HEIGHT
 * [LOG]
 *
 * FILE is H.264 with start codes, in the folder of this program. It goes to
 * Renesas' OpenMAX decoder, the same way as in the IHU's own playback filter,
 * so everything from there down to the hardware is used. Each picture that
 * comes out is one line in the log, with a checksum of what can be seen of it.
 * LOG is a mask for the messages of the decoder's libraries, such as 65535.
 * tools/video-reference.cpp makes such files, and the checksums to expect.
 */
#include <windows.h>

typedef struct {
    DWORD size, version, port, direction, count, minimum, length;
    DWORD enabled, populated, domain;
    char *mime;
    void *render;
    DWORD width, height;
    LONG stride;
    DWORD slice_height, bitrate, framerate, conceal, compression, colour;
    void *window;
    DWORD contiguous, alignment;
} Port;

typedef struct {
    DWORD size, version;
    BYTE *data;
    DWORD room, filled, offset;
    void *app, *platform, *input, *output, *target, *mark;
    DWORD ticks, unused;
    LONGLONG time;
    DWORD flags, output_port, input_port;
} Buffer;

typedef struct Component Component;
struct Component {
    DWORD size, version;
    void *component, *application;
    void *get_version;
    DWORD (__cdecl *command)(Component *, DWORD, DWORD, void *);
    DWORD (__cdecl *get)(Component *, DWORD, void *);
    DWORD (__cdecl *set)(Component *, DWORD, void *);
    void *get_config, *set_config, *get_index, *get_state, *tunnel, *use;
    DWORD (__cdecl *allocate)(Component *, Buffer **, DWORD, void *, DWORD);
    DWORD (__cdecl *release)(Component *, DWORD, Buffer *);
    DWORD (__cdecl *empty)(Component *, Buffer *);
    DWORD (__cdecl *fill)(Component *, Buffer *);
};

enum { VIDEO_INIT = 0x1000004, PORT_DEFINITION = 0x2000001,
       PORT_FORMAT = 0x6000001, STORE_UNIT = 0x7f005000 };
enum { SET_STATE = 0, LOADED = 1, IDLE = 2, EXECUTING = 3 };
enum { END_OF_STREAM = 1, END_OF_FRAME = 0x10 };
enum { NV12 = 21, MOST_BUFFERS = 32 };

static HANDLE changed, reached;
static CRITICAL_SECTION lock;
static Buffer *input[MOST_BUFFERS], *output[MOST_BUFFERS];
static Buffer *free_input[MOST_BUFFERS], *full[MOST_BUFFERS];
static DWORD free_inputs, fulls;
static DWORD version, failure, table[256];
static Port ports[2];

static void say(const WCHAR *format, ...)
{
    WCHAR line[256];
    va_list list;

    va_start(list, format);
    wvsprintfW(line, format, list);
    va_end(list);
    OutputDebugStringW(line);
}

static DWORD __cdecl on_event(Component *c, void *app, DWORD event,
                              DWORD one, DWORD two, void *data)
{
    if (event == 0 && one == SET_STATE) {
        SetEvent(reached);
    } else if (event == 1) {
        say(L"video-test: decoder error %08x %08x\r\n", one, two);
        failure = one;
        SetEvent(changed);
        SetEvent(reached);
    } else if (event == 3) {
        say(L"video-test: port %d has new settings\r\n", one);
    }
    return 0;
}

static DWORD __cdecl on_empty(Component *c, void *app, Buffer *buffer)
{
    EnterCriticalSection(&lock);
    free_input[free_inputs++] = buffer;
    LeaveCriticalSection(&lock);
    SetEvent(changed);
    return 0;
}

static DWORD __cdecl on_full(Component *c, void *app, Buffer *buffer)
{
    EnterCriticalSection(&lock);
    full[fulls++] = buffer;
    LeaveCriticalSection(&lock);
    SetEvent(changed);
    return 0;
}

static void *callbacks[3] = { on_event, on_empty, on_full };

static Buffer *take(Buffer **list, DWORD *count)
{
    Buffer *result = NULL;
    DWORD i;

    EnterCriticalSection(&lock);
    if (*count) {
        result = list[0];
        for (i = 1; i < *count; i++) {
            list[i - 1] = list[i];
        }
        (*count)--;
    }
    LeaveCriticalSection(&lock);
    return result;
}

static DWORD checksum(DWORD sum, const BYTE *data, DWORD count)
{
    while (count--) {
        sum = table[(sum ^ *data++) & 0xff] ^ sum >> 8;
    }
    return sum;
}

static void make_table(void)
{
    DWORD i, j, value;

    for (i = 0; i < 256; i++) {
        for (value = i, j = 0; j < 8; j++) {
            value = value & 1 ? value >> 1 ^ 0xedb88320 : value >> 1;
        }
        table[i] = value;
    }
}

/* Where the picture after the one at "at" starts, or the end */
static DWORD next_picture(const BYTE *data, DWORD at, DWORD size)
{
    BOOL slice = FALSE;
    DWORD kind, start;

    for (; at + 4 < size; at++) {
        if (data[at] || data[at + 1] || data[at + 2] != 1) {
            continue;
        }
        start = at && !data[at - 1] ? at - 1 : at;
        kind = data[at + 3] & 31;
        if (slice && ((kind >= 6 && kind <= 9) ||
                      ((kind == 1 || kind == 5) && data[at + 4] & 0x80))) {
            return start;
        }
        slice |= kind == 1 || kind == 5;
        at += 3;
    }
    return size;
}

static BYTE *load(const WCHAR *name, DWORD *size)
{
    WCHAR path[MAX_PATH * 2];
    DWORD i, end = GetModuleFileNameW(NULL, path, MAX_PATH);
    HANDLE file;
    BYTE *data;

    while (end && path[end - 1] != '\\') {
        end--;
    }
    for (i = 0; name[i] && i < MAX_PATH; i++) {
        path[end++] = name[i];
    }
    path[end] = 0;
    file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL,
                       OPEN_EXISTING, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        return NULL;
    }
    *size = GetFileSize(file, NULL);
    data = VirtualAlloc(NULL, *size, MEM_COMMIT, PAGE_READWRITE);
    if (data && !ReadFile(file, data, *size, size, NULL)) {
        data = NULL;
    }
    CloseHandle(file);
    return data;
}

static BOOL failed(const WCHAR *step, DWORD error)
{
    if (error) {
        say(L"video-test: %s failed: %08x\r\n", step, error);
    }
    return error != 0;
}

static BOOL set_up(Component *c, DWORD width, DWORD height)
{
    DWORD format[7] = { sizeof(format) }, unit[4] = { sizeof(unit) };
    DWORD video[4] = { sizeof(video) };
    DWORD i;

    if (failed(L"VideoInit", c->get(c, VIDEO_INIT, video))) {
        return FALSE;
    }
    version = video[1];
    for (i = 0; i < 2; i++) {
        ports[i].size = sizeof(Port);
        ports[i].version = version;
        ports[i].port = i;
        if (failed(L"Get port", c->get(c, PORT_DEFINITION, &ports[i]))) {
            return FALSE;
        }
        ports[i].width = width;
        ports[i].height = height;
        if (i) {
            ports[i].colour = NV12;
        }
        if (failed(L"Set port", c->set(c, PORT_DEFINITION, &ports[i]))) {
            return FALSE;
        }
    }
    format[1] = version;
    format[2] = 1;
    if (failed(L"Get format", c->get(c, PORT_FORMAT, format))) {
        return FALSE;
    }
    format[5] = NV12;
    if (failed(L"Set format", c->set(c, PORT_FORMAT, format))) {
        return FALSE;
    }
    unit[1] = version;
    if (failed(L"Get store unit", c->get(c, STORE_UNIT, unit))) {
        return FALSE;
    }
    unit[3] = 0;                /* a whole picture in each buffer */
    if (failed(L"Set store unit", c->set(c, STORE_UNIT, unit))) {
        return FALSE;
    }
    for (i = 0; i < 2; i++) {
        c->get(c, PORT_DEFINITION, &ports[i]);
        say(L"video-test: port %d: %d buffers of %d, %dx%d, stride %d, %d "
            L"lines, format %x\r\n", i, ports[i].count, ports[i].length,
            ports[i].width, ports[i].height, ports[i].stride,
            ports[i].slice_height, ports[i].colour);
        if (ports[i].count > MOST_BUFFERS) {
            return FALSE;
        }
    }
    return TRUE;
}

static BOOL state(Component *c, DWORD wanted)
{
    if (failed(L"Command", c->command(c, SET_STATE, wanted, NULL))) {
        return FALSE;
    }
    if (wanted != EXECUTING) {
        return TRUE;            /* also needs the buffers */
    }
    return WaitForSingleObject(reached, 5000) == WAIT_OBJECT_0 && !failure;
}

static DWORD play(Component *c, const BYTE *data, DWORD size, DWORD width,
                  DWORD height)
{
    DWORD at = 0, end, sent = 0, count = 0, sum, row, start = GetTickCount();
    LONG stride = 0;
    DWORD lines = 0;
    BOOL last = FALSE, done = FALSE;
    const BYTE *picture;
    Buffer *buffer;

    while (!done && !failure) {
        while (!last && (buffer = take(free_input, &free_inputs))) {
            end = next_picture(data, at, size);
            if (end - at > buffer->room) {
                say(L"video-test: picture %d is too large\r\n", sent);
                return 0;
            }
            memcpy(buffer->data, data + at, end - at);
            buffer->offset = 0;
            buffer->filled = end - at;
            buffer->flags = END_OF_FRAME;
            buffer->time = (LONGLONG)sent * 33333;
            last = end == size;
            if (last) {
                buffer->flags |= END_OF_STREAM;
            }
            at = end;
            sent++;
            if (failed(L"EmptyThisBuffer", c->empty(c, buffer))) {
                return 0;
            }
        }
        while ((buffer = take(full, &fulls))) {
            if (buffer->filled) {
                if (!count) {
                    /* Now it knows how its pictures are laid out */
                    c->get(c, PORT_DEFINITION, &ports[1]);
                    stride = ports[1].stride;
                    lines = ports[1].slice_height;
                    say(L"video-test: %dx%d, stride %d, %d lines, %d bytes"
                        L"\r\n", ports[1].width, ports[1].height, stride,
                        lines, buffer->filled);
                    if (stride < (LONG)width || lines < height ||
                        stride * lines * 3 / 2 > buffer->room) {
                        return 0;
                    }
                }
                picture = buffer->data + buffer->offset;
                sum = 0xffffffff;
                for (row = 0; row < height; row++) {
                    sum = checksum(sum, picture + row * stride, width);
                }
                for (row = 0; row < height / 2; row++) {
                    sum = checksum(sum, picture + (lines + row) * stride,
                                   width);
                }
                say(L"video-test: picture %d %08x\r\n", count++, ~sum);
            }
            if (buffer->flags & END_OF_STREAM) {
                done = TRUE;
                break;
            }
            buffer->filled = 0;
            buffer->flags = 0;
            if (failed(L"FillThisBuffer", c->fill(c, buffer))) {
                return 0;
            }
        }
        if (!done && WaitForSingleObject(changed, 15000) != WAIT_OBJECT_0) {
            say(L"video-test: the decoder does not answer\r\n");
            break;
        }
    }
    say(L"video-test: %s, %d of %d pictures in %d ms\r\n",
        done ? L"done" : L"stopped", count, sent, GetTickCount() - start);
    return done;
}

static DWORD number(WCHAR **line)
{
    DWORD result = 0;

    while (**line == ' ') {
        *(*line)++ = 0;
    }
    while (**line >= '0' && **line <= '9') {
        result = result * 10 + *(*line)++ - '0';
    }
    return result;
}

static DWORD run(WCHAR *line)
{
    WCHAR *name = line;
    HMODULE core = LoadLibraryW(L"\\Windows\\libomxr_core.dll");
    DWORD (__cdecl *log_mode)(DWORD);
    DWORD (__cdecl *init)(void);
    DWORD (__cdecl *get_handle)(Component **, const char *, void *, void **);
    DWORD (__cdecl *free_handle)(Component *);
    DWORD (__cdecl *end)(void);
    DWORD size, width, height, log, i, result;
    Component *c;
    BYTE *data;

    while (*line && *line != ' ') {
        line++;
    }
    width = number(&line);
    height = number(&line);
    log = number(&line);
    data = load(name, &size);
    if (!data || !width || !height) {
        say(L"video-test: no video, or no size\r\n");
        return 1;
    }
    if (!core) {
        say(L"video-test: no OpenMAX library: %d\r\n", GetLastError());
        return 1;
    }
    log_mode = (void *)GetProcAddressW(core, L"OMXR_SetLogMode");
    init = (void *)GetProcAddressW(core, L"OMX_Init");
    get_handle = (void *)GetProcAddressW(core, L"OMX_GetHandle");
    free_handle = (void *)GetProcAddressW(core, L"OMX_FreeHandle");
    end = (void *)GetProcAddressW(core, L"OMX_Deinit");
    log_mode(log);
    if (failed(L"OMX_Init", init())) {
        return 1;
    }
    if (failed(L"OMX_GetHandle",
               get_handle(&c, "OMX.RENESAS.VIDEO.DECODER.H264", NULL,
                          callbacks))) {
        end();
        return 1;
    }
    if (!set_up(c, width, height) || !state(c, IDLE)) {
        return 1;
    }
    for (i = 0; i < ports[0].count; i++) {
        if (failed(L"Input buffer", c->allocate(c, &input[i], 0, NULL,
                                                ports[0].length))) {
            return 1;
        }
        free_input[free_inputs++] = input[i];
    }
    for (i = 0; i < ports[1].count; i++) {
        if (failed(L"Output buffer", c->allocate(c, &output[i], 1, NULL,
                                                 ports[1].length))) {
            return 1;
        }
    }
    if (WaitForSingleObject(reached, 5000) != WAIT_OBJECT_0 || failure ||
        !state(c, EXECUTING)) {
        say(L"video-test: the decoder does not start\r\n");
        return 1;
    }
    for (i = 0; i < ports[1].count; i++) {
        c->fill(c, output[i]);
    }
    result = play(c, data, size, width, height);
    if (result && state(c, IDLE) &&
        WaitForSingleObject(reached, 5000) == WAIT_OBJECT_0) {
        state(c, LOADED);
        for (i = 0; i < ports[0].count; i++) {
            c->release(c, 0, input[i]);
        }
        for (i = 0; i < ports[1].count; i++) {
            c->release(c, 1, output[i]);
        }
        WaitForSingleObject(reached, 5000);
        free_handle(c);
        end();
        say(L"video-test: closed\r\n");
    }
    return !result;
}

int WINAPI entry(HINSTANCE instance, HINSTANCE previous, WCHAR *line, int show)
{
    changed = CreateEventW(NULL, FALSE, FALSE, NULL);
    reached = CreateEventW(NULL, FALSE, FALSE, NULL);
    InitializeCriticalSection(&lock);
    make_table();
    ExitProcess(run(line));
    return 0;
}
