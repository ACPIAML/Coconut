/*
 * Test videos for the video decoder, with Windows' own H.264 encoder, and the
 * pictures that Windows' own decoder makes of them.
 *
 *   video-reference make FILE WIDTH HEIGHT FRAMES PROFILE CABAC B-FRAMES
 *                        REFERENCES SLICE-ROWS QUALITY
 *   video-reference check FILE WIDTH HEIGHT [RAW]
 *
 * PROFILE is 66 (baseline), 77 (main) or 100 (high). "check" prints a checksum
 * for each picture, like agent/video-test.c. RAW gets the pictures as NV12.
 * Build: x86_64-w64-mingw32-g++ -O2 -static tools/video-reference.cpp
 *        -lmfplat -lmfuuid -lole32 -loleaut32 -lstrmiids
 */
#include <windows.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mferror.h>
#include <mftransform.h>
#include <codecapi.h>
#include <strmif.h>
#include <initguid.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <vector>

DEFINE_GUID(ENCODER, 0x6ca50344, 0x051a, 0x4ded, 0x97, 0x79, 0xa4, 0x33, 0x05,
            0x16, 0x5e, 0x35);
DEFINE_GUID(DECODER, 0x62ce7e72, 0x4c71, 0x4d20, 0xb1, 0x5d, 0x45, 0x28, 0x31,
            0xa8, 0x7d, 0x9d);
DEFINE_GUID(CODEC_API, 0x901db4c7, 0x31ce, 0x41a2, 0x85, 0xdc, 0x8f, 0xa0,
            0xbf, 0x41, 0xb8, 0xda);

#define CHECK(x) do { HRESULT r_ = (x); if (FAILED(r_)) { \
    fprintf(stderr, "%s: %08lx\n", #x, r_); exit(1); } } while (0)

static void set(ICodecAPI *api, const GUID &key, ULONG value, bool flag = false)
{
    VARIANT v;
    VariantInit(&v);
    v.vt = flag ? VT_BOOL : VT_UI4;
    if (flag) {
        v.boolVal = value ? VARIANT_TRUE : VARIANT_FALSE;
    } else {
        v.ulVal = value;
    }
    HRESULT r = api->SetValue(&key, &v);
    if (FAILED(r)) {
        fprintf(stderr, "setting %08lx not taken: %08lx\n", key.Data1, r);
    }
}

static IMFMediaType *type(const GUID &format, UINT32 w, UINT32 h)
{
    IMFMediaType *t;
    CHECK(MFCreateMediaType(&t));
    t->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
    t->SetGUID(MF_MT_SUBTYPE, format);
    MFSetAttributeSize(t, MF_MT_FRAME_SIZE, w, h);
    MFSetAttributeRatio(t, MF_MT_FRAME_RATE, 30, 1);
    MFSetAttributeRatio(t, MF_MT_PIXEL_ASPECT_RATIO, 1, 1);
    t->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive);
    return t;
}

static IMFSample *sample(const uint8_t *data, size_t size, LONGLONG time)
{
    IMFSample *s;
    IMFMediaBuffer *b;
    BYTE *p;
    CHECK(MFCreateSample(&s));
    CHECK(MFCreateMemoryBuffer(size, &b));
    b->Lock(&p, NULL, NULL);
    if (data) {
        memcpy(p, data, size);
        b->SetCurrentLength(size);
    }
    b->Unlock();
    s->AddBuffer(b);
    b->Release();
    s->SetSampleTime(time);
    s->SetSampleDuration(333333);
    return s;
}

/* False if it needs more input */
template <class F> static bool take(IMFTransform *t, UINT32 w, UINT32 h, F f)
{
    MFT_OUTPUT_STREAM_INFO info;
    MFT_OUTPUT_DATA_BUFFER out = {};
    DWORD status, size;
    BYTE *p;
    IMFMediaBuffer *b;

    CHECK(t->GetOutputStreamInfo(0, &info));
    if (!(info.dwFlags & MFT_OUTPUT_STREAM_PROVIDES_SAMPLES)) {
        out.pSample = sample(NULL, info.cbSize ? info.cbSize : w * h * 2, 0);
    }
    HRESULT r = t->ProcessOutput(0, 1, &out, &status);
    if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) {
        if (out.pSample) {
            out.pSample->Release();
        }
        return false;
    }
    if (r == MF_E_TRANSFORM_STREAM_CHANGE) {
        IMFMediaType *n;
        GUID g;
        for (DWORD i = 0; SUCCEEDED(t->GetOutputAvailableType(0, i, &n)); i++) {
            n->GetGUID(MF_MT_SUBTYPE, &g);
            if (g == MFVideoFormat_NV12) {
                CHECK(t->SetOutputType(0, n, 0));
                break;
            }
        }
        return true;
    }
    CHECK(r);
    CHECK(out.pSample->ConvertToContiguousBuffer(&b));
    b->Lock(&p, NULL, &size);
    f(p, size);
    b->Unlock();
    b->Release();
    out.pSample->Release();
    return true;
}

/* Moving shapes, slow gradients and noise, so that all prediction is used */
static void draw(std::vector<uint8_t> &out, int w, int h, int n)
{
    static uint32_t seed = 1;
    out.resize(w * h * 3 / 2);
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++) {
            int px = x * 4 + n * 13, py = y * 4 - n * 7;
            int v = 110 + 60 * sin(px / 90.0) * cos(py / 70.0);
            if (((px >> 6) + (py >> 6)) % 7 == 0) {
                v += 50;
            }
            int bx = (n * 9) % (w + 60) - 30, by = h / 2 + h / 3 * sin(n / 6.0);
            if (abs(x - bx) < 24 && abs(y - by) < 20) {
                v = 30 + ((x - bx) * (y - by) & 63) * 3;
            }
            if (y < h / 4 && x > w / 2) {
                seed = seed * 1103515245 + 12345;
                v += (seed >> 16) % 24;
            }
            if (n % 40 > 30) {
                v = v * (50 - n % 40) / 20;     /* a fade */
            }
            out[y * w + x] = v < 0 ? 0 : v > 255 ? 255 : v;
        }
    }
    for (int y = 0; y < h / 2; y++) {
        for (int x = 0; x < w / 2; x++) {
            out[w * h + y * w + x * 2] = 128 + 70 * sin((x + n * 2) / 31.0);
            out[w * h + y * w + x * 2 + 1] =
                128 + 70 * cos((y * 2 + x - n * 3) / 40.0);
        }
    }
}

static void make(char **a)
{
    int w = atoi(a[1]), h = atoi(a[2]), frames = atoi(a[3]);
    int rows = atoi(a[8]);
    IMFTransform *t;
    ICodecAPI *api;
    std::vector<uint8_t> picture;
    FILE *f = fopen(a[0], "wb");

    CHECK(CoCreateInstance(ENCODER, NULL, CLSCTX_ALL, IID_IMFTransform,
                           (void **)&t));
    CHECK(t->QueryInterface(CODEC_API, (void **)&api));
    IMFMediaType *o = type(MFVideoFormat_H264, w, h);
    o->SetUINT32(MF_MT_MPEG2_PROFILE, atoi(a[4]));
    o->SetUINT32(MF_MT_AVG_BITRATE, 4000000);
    set(api, CODECAPI_AVEncCommonRateControlMode,
        eAVEncCommonRateControlMode_Quality);
    set(api, CODECAPI_AVEncCommonQuality, atoi(a[9]));
    set(api, CODECAPI_AVEncMPVGOPSize, 25);
    set(api, CODECAPI_AVEncMPVDefaultBPictureCount, atoi(a[6]));
    set(api, CODECAPI_AVEncVideoMaxNumRefFrame, atoi(a[7]));
    CHECK(t->SetOutputType(0, o, 0));
    CHECK(t->SetInputType(0, type(MFVideoFormat_NV12, w, h), 0));
    set(api, CODECAPI_AVEncH264CABACEnable, atoi(a[5]), true);
    if (rows) {
        set(api, CODECAPI_AVEncSliceControlMode, 2);
        set(api, CODECAPI_AVEncSliceControlSize, rows);
    }
    t->ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0);
    auto save = [&](BYTE *p, DWORD size) { fwrite(p, 1, size, f); };
    for (int i = 0; i < frames; i++) {
        draw(picture, w, h, i);
        CHECK(t->ProcessInput(0, sample(picture.data(), picture.size(),
                                        i * 333333LL), 0));
        while (take(t, w, h, save)) {
        }
    }
    t->ProcessMessage(MFT_MESSAGE_COMMAND_DRAIN, 0);
    while (take(t, w, h, save)) {
    }
    fclose(f);
}

static uint32_t checksum(uint32_t sum, const uint8_t *p, int n)
{
    while (n--) {
        sum ^= *p++;
        for (int i = 0; i < 8; i++) {
            sum = sum & 1 ? sum >> 1 ^ 0xedb88320 : sum >> 1;
        }
    }
    return sum;
}

static void check(char **a, bool raw)
{
    int w = atoi(a[1]), h = atoi(a[2]), count = 0;
    int cw = (w + 15) & ~15, ch = (h + 15) & ~15;
    IMFTransform *t;
    std::vector<uint8_t> data;
    FILE *f = fopen(a[0], "rb"), *o = raw ? fopen(a[3], "wb") : NULL;

    fseek(f, 0, SEEK_END);
    data.resize(ftell(f));
    rewind(f);
    fread(data.data(), 1, data.size(), f);
    CHECK(CoCreateInstance(DECODER, NULL, CLSCTX_ALL, IID_IMFTransform,
                           (void **)&t));
    CHECK(t->SetInputType(0, type(MFVideoFormat_H264, w, h), 0));
    CHECK(t->SetOutputType(0, type(MFVideoFormat_NV12, w, h), 0));
    t->ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0);
    auto print = [&](BYTE *p, DWORD size) {
        uint32_t sum = ~0u;
        for (int y = 0; y < h; y++) {
            sum = checksum(sum, p + y * cw, w);
            if (o) {
                fwrite(p + y * cw, 1, w, o);
            }
        }
        for (int y = 0; y < h / 2; y++) {
            sum = checksum(sum, p + (ch + y) * cw, w);
            if (o) {
                fwrite(p + (ch + y) * cw, 1, w, o);
            }
        }
        printf("picture %d %08x\n", count++, ~sum);
    };
    for (size_t at = 0, n; at < data.size(); at += n) {
        n = std::min<size_t>(4096, data.size() - at);
        IMFSample *s = sample(&data[at], n, 0);
        while (t->ProcessInput(0, s, 0) == MF_E_NOTACCEPTING) {
            take(t, cw, ch, print);
        }
        s->Release();
    }
    t->ProcessMessage(MFT_MESSAGE_NOTIFY_END_OF_STREAM, 0);
    t->ProcessMessage(MFT_MESSAGE_COMMAND_DRAIN, 0);
    while (take(t, cw, ch, print)) {
    }
}

int main(int argc, char **argv)
{
    CHECK(CoInitializeEx(NULL, COINIT_MULTITHREADED));
    CHECK(MFStartup(MF_VERSION));
    if (argc == 12 && !strcmp(argv[1], "make")) {
        make(argv + 2);
    } else if (argc >= 5 && !strcmp(argv[1], "check")) {
        check(argv + 2, argc > 5);
    } else {
        fprintf(stderr, "See the start of video-reference.cpp\n");
        return 2;
    }
    return 0;
}
