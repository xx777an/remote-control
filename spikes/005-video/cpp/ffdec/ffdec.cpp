// Spike: decode H.264 with FFmpeg + D3D11VA and measure the decoder delay the way the
// remote client needs it (feed one access unit, get the frame out immediately).
//
//   ffdec.exe <stream.h264> [headless]
//
// Prints, for every output frame: the packet index that produced it, so the delay in
// frames is visible, plus whether the frame is a D3D11 texture we can sample directly.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

extern "C" {
#include <libavcodec/avcodec.h>
#include <libavutil/hwcontext.h>
#include <libavutil/hwcontext_d3d11va.h>
#include <libavutil/opt.h>
#include <libavutil/pixdesc.h>
}

static enum AVPixelFormat pick_fmt(AVCodecContext* c, const enum AVPixelFormat* fmts) {
    for (const enum AVPixelFormat* p = fmts; *p != AV_PIX_FMT_NONE; ++p) {
        if (*p == AV_PIX_FMT_D3D11) return *p;
    }
    return fmts[0];
}

int main(int argc, char** argv) {
    if (argc < 2) { printf("usage: ffdec <stream.h264>\n"); return 2; }
    FILE* f = fopen(argv[1], "rb");
    if (!f) { printf("cannot open %s\n", argv[1]); return 2; }
    fseek(f, 0, SEEK_END); long n = ftell(f); fseek(f, 0, SEEK_SET);
    std::vector<uint8_t> buf((size_t)n);
    if (fread(buf.data(), 1, buf.size(), f) != buf.size()) { printf("short read\n"); return 2; }
    fclose(f);
    printf("input %ld bytes\n", n);

    const AVCodec* dec = avcodec_find_decoder(AV_CODEC_ID_H264);
    if (!dec) { printf("no h264 decoder\n"); return 1; }
    AVCodecContext* c = avcodec_alloc_context3(dec);
    c->flags |= AV_CODEC_FLAG_LOW_DELAY;
    c->thread_count = 1;
    av_opt_set(c->priv_data, "flags", "low_delay", 0);
    c->get_format = pick_fmt;

    AVBufferRef* dev = nullptr;
    int hr = av_hwdevice_ctx_create(&dev, AV_HWDEVICE_TYPE_D3D11VA, nullptr, nullptr, 0);
    printf("d3d11va device: %d\n", hr);
    if (hr < 0) return 1;
    c->hw_device_ctx = av_buffer_ref(dev);

    if (avcodec_open2(c, dec, nullptr) < 0) { printf("open failed\n"); return 1; }
    printf("decoder %s threads=%d low_delay=%d\n", dec->name, c->thread_count,
           (c->flags & AV_CODEC_FLAG_LOW_DELAY) ? 1 : 0);

    AVCodecParserContext* ps = av_parser_init(AV_CODEC_ID_H264);
    AVPacket* pkt = av_packet_alloc();
    AVFrame* fr = av_frame_alloc();

    size_t off = 0;
    int sent = 0, got = 0, worst = 0, sum = 0;
    std::vector<int> delays;
    while (off < buf.size()) {
        uint8_t* out = nullptr; int outn = 0;
        int used = av_parser_parse2(ps, c, &out, &outn, buf.data() + off, (int)(buf.size() - off),
                                    AV_NOPTS_VALUE, AV_NOPTS_VALUE, 0);
        off += (size_t)used;
        if (outn > 0) {
            av_packet_unref(pkt);
            pkt->data = out; pkt->size = outn;
            pkt->pts = sent; pkt->dts = sent;
            if (avcodec_send_packet(c, pkt) >= 0) sent++;
            while (avcodec_receive_frame(c, fr) == 0) {
                int delay = sent - 1 - (int)fr->pts;
                delays.push_back(delay);
                sum += delay;
                if (delay > worst) worst = delay;
                if (got < 6) {
                    printf("frame %d  from packet pts=%lld  delay=%d frames  fmt=%s  tex=%p sub=%lld\n",
                           got, (long long)fr->pts, delay,
                           av_get_pix_fmt_name((enum AVPixelFormat)fr->format),
                           (void*)fr->data[0], (long long)fr->data[1]);
                }
                got++;
                av_frame_unref(fr);
            }
        }
    }
    // flush
    avcodec_send_packet(c, nullptr);
    while (avcodec_receive_frame(c, fr) == 0) { got++; av_frame_unref(fr); }
    printf("packets=%d frames=%d  avg delay=%.2f frames  worst=%d\n", sent, got,
           delays.empty() ? 0.0 : (double)sum / delays.size(), worst);
    if (!delays.empty()) {
        int hist[8] = {0};
        for (int d : delays) hist[d < 0 ? 0 : (d > 7 ? 7 : d)]++;
        printf("delay histogram 0..7+:");
        for (int i = 0; i < 8; i++) printf(" %d", hist[i]);
        printf("\n");
    }
    av_frame_free(&fr); av_packet_free(&pkt); av_parser_close(ps);
    avcodec_free_context(&c); av_buffer_unref(&dev);
    return 0;
}
