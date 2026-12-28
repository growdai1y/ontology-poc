/* Offline playbin3 observation with a real decoder and a counting video sink. */
#include <gst/gst.h>
#include <stdio.h>

static gint video_count;
static void handoff(GstElement *sink, GstBuffer *buffer, GstPad *pad, gpointer data) {
    g_atomic_int_inc(&video_count);
}

int main(int argc, char **argv) {
    if (argc != 2 || !g_str_has_prefix(argv[1], "http://127.0.0.1:")) return 2;
    gst_init(&argc, &argv);
    guint major, minor, micro, nano;
    gst_version(&major, &minor, &micro, &nano);
    GstElement *play = gst_element_factory_make("playbin3", NULL);
    GstElement *video = gst_element_factory_make("fakesink", NULL);
    GstElement *text = gst_element_factory_make("fakesink", NULL);
    if (!play || !video || !text) return 3;
    g_object_set(video, "sync", FALSE, "signal-handoffs", TRUE, NULL);
    g_object_set(text, "sync", FALSE, NULL);
    g_signal_connect(video, "handoff", G_CALLBACK(handoff), NULL);
    g_object_set(play, "uri", argv[1], "video-sink", video, "text-sink", text, NULL);
    GstBus *bus = gst_element_get_bus(play);
    gst_element_set_state(play, GST_STATE_PLAYING);
    GstMessage *m = gst_bus_timed_pop_filtered(bus, 10*GST_SECOND, GST_MESSAGE_EOS|GST_MESSAGE_ERROR);
    printf("%u.%u.%u\n", major, minor, micro);
    if (!m) puts("timeout");
    else if (GST_MESSAGE_TYPE(m) == GST_MESSAGE_ERROR) {
        GError *err = NULL;
        gst_message_parse_error(m, &err, NULL);
        printf("error\t%s\t%s\n", GST_OBJECT_NAME(m->src), err->message);
        g_error_free(err);
    } else puts("eos");
    printf("%d\n", g_atomic_int_get(&video_count));
    gst_element_set_state(play, GST_STATE_NULL);
    if (m) gst_message_unref(m);
    gst_object_unref(bus);
    gst_object_unref(play);
    return 0;
}
