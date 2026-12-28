/* Linux typefinding boundary. Only stream storage and the caps sink are stand-ins. */
#include <gst/gst.h>
#include <gst/base/gsttypefindhelper.h>
#include <stdio.h>
#include <string.h>

typedef GstPipeline GstHLSDemux;
typedef GstPad GstAdaptiveDemux2Stream;
typedef enum {
    GST_HLS_PARSER_NONE, GST_HLS_PARSER_MPEGTS, GST_HLS_PARSER_ID3,
    GST_HLS_PARSER_WEBVTT, GST_HLS_PARSER_ISOBMFF
} GstHLSParserType;
typedef struct {
    GstBuffer *pending_typefind_buffer;
    GstHLSParserType parser_type;
    GstClockTime presentation_offset;
    gboolean do_typefind;
    GstCaps *observed;
} GstHLSDemuxStream;
#define GST_HLS_DEMUX_STREAM_CAST(s) ((GstHLSDemuxStream *)g_object_get_data(G_OBJECT(s),"state"))

static void gst_adaptive_demux2_stream_set_caps(GstAdaptiveDemux2Stream *stream, GstCaps *caps) {
    GST_HLS_DEMUX_STREAM_CAST(stream)->observed = caps;
}

/* Exact functions and static WebVTT caps pulled from a pinned export at build time. */
#include "selected.h"

static guint probes;
static void observed_find(GstTypeFind *tf, gpointer data) {
    ++probes;
    webvtt_type_find(tf, data);
}

static void run(GstHLSDemux *pipeline, GstBus *bus, const char *name, const char *payload) {
    GstPad *stream = gst_pad_new(NULL, GST_PAD_SRC);
    GstHLSDemuxStream state = {.do_typefind=TRUE};
    g_object_set_data(G_OBJECT(stream), "state", &state);
    gsize size = strlen(payload);
    guint8 *data = g_malloc0(size + 64);
    memcpy(data, payload, size);
    GstBuffer *buffer = gst_buffer_new_wrapped_full(GST_MEMORY_FLAG_ZERO_PADDED,
            data, size + 64, 0, size, data, g_free);
    GstBuffer *original = buffer;
    for (gint eos = 0; eos <= 1; ++eos) {
        if (eos) {
            /* Same move from pending as finish_fragment. No new bytes arrive. */
            g_assert(state.pending_typefind_buffer == original && buffer == NULL);
            buffer = state.pending_typefind_buffer;
            state.pending_typefind_buffer = NULL;
            /* Keep the original alive while observing ownership, never consume a stale result. */
            gst_buffer_ref(original);
        }
        probes = 0;
        GstFlowReturn ret = GST_FLOW_ERROR;
        gboolean done = gst_hls_demux_typefind_stream(pipeline, stream, &buffer, eos, &ret);
        GstMessage *msg = gst_bus_pop_filtered(bus, GST_MESSAGE_ERROR);
        GError *error = NULL;
        if (msg)
            gst_message_parse_error(msg, &error, NULL);
        gchar *caps = state.observed ? gst_caps_to_string(state.observed) : NULL;
        const char *parser = state.parser_type == GST_HLS_PARSER_WEBVTT ? "WEBVTT" :
                             state.parser_type == GST_HLS_PARSER_NONE ? "NONE" : "OTHER";
        int refs = GST_MINI_OBJECT_REFCOUNT_VALUE(original);
        printf("%s\t%zu\t%d\t%d\t%d\t%s\t%zu\t%s\t%s\t%s\t%d\t%u\t%d\t%d\t%d\n",
            name, size, eos, done, ret, gst_flow_get_name(ret),
            state.pending_typefind_buffer ? gst_buffer_get_size(state.pending_typefind_buffer) : 0,
            parser, caps ? caps : "", error ? error->message : "", error ? error->code : 0,
            probes, state.do_typefind, buffer == original, refs);
        g_clear_error(&error);
        if (msg) gst_message_unref(msg);
        g_free(caps);
        if (eos) {
            if (buffer == original && refs == 2) gst_buffer_unref(buffer);
            gst_buffer_unref(original);
        }
    }
    if (state.observed) gst_caps_unref(state.observed);
    gst_object_unref(stream);
}

int main(void) {
    gst_init(NULL, NULL);
    guint major, minor, micro, nano;
    gst_version(&major, &minor, &micro, &nano);
    printf("%u.%u.%u\n", major, minor, micro);
    if (!gst_type_find_register(NULL, "application/x-subtitle-vtt", GST_RANK_MARGINAL,
                                observed_find, "vtt", WEBVTT_CAPS, NULL, NULL))
        return 2;
    GList *factories = gst_type_find_factory_get_list();
    if (g_list_length(factories) != 1) return 3;
    gst_plugin_feature_list_free(factories);
    GstElement *pipeline = gst_pipeline_new("probe");
    GstBus *bus = gst_element_get_bus(pipeline);
    static const char *cases[][2] = {
        {"header6","WEBVTT"}, {"lf7","WEBVTT\n"}, {"crlf8","WEBVTT\r\n"},
        {"space9","WEBVTT   "}, {"space10","WEBVTT    "},
        {"space11","WEBVTT     "}, {"space12","WEBVTT      "},
        {"cue","WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHello\n"},
        {"invalid7","WEBVTTX"}, {"unrelated","NOT-VTT"}, {"embedded","xxWEBVTT"},
        {"bom9","\xef\xbb\xbfWEBVTT"}, {"bom10","\xef\xbb\xbfWEBVTT\n"}
    };
    guint count = g_getenv("TVKB_INCIDENT_ONLY") ? 1 : G_N_ELEMENTS(cases);
    for (guint i = 0; i < count; ++i)
        run(GST_PIPELINE(pipeline), bus, cases[i][0], cases[i][1]);
    gst_object_unref(bus);
    gst_object_unref(pipeline);
    return 0;
}
