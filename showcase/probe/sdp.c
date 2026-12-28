/* Synthetic audio offers. The same input is passed to both API strategies. */
#include <gst/sdp/sdp.h>
#include <stdio.h>

static void measure(GstCaps *caps, gboolean each) {
    GstSDPMedia *media = NULL;
    if (gst_sdp_media_new(&media) != GST_SDP_OK)
        g_error("cannot create SDP media");
    GstSDPResult status = GST_SDP_OK;
    if (each) {
        for (guint i = 0; i < gst_caps_get_size(caps) && status == GST_SDP_OK; ++i) {
#ifdef BOTH
            status = gst_sdp_media_add_media_from_structure(gst_caps_get_structure(caps, i), media);
#else
            GstCaps *single = gst_caps_copy_nth(caps, i);
            status = gst_sdp_media_set_media_from_caps(single, media);
            gst_caps_unref(single);
#endif
        }
    } else {
        status = gst_sdp_media_set_media_from_caps(caps, media);
    }
    printf("%d", status);
    for (guint i = 0; i < gst_sdp_media_formats_len(media); ++i) {
        const char *map = gst_sdp_media_get_attribute_val_n(media, "rtpmap", i);
        printf("\t%s\t%s", gst_sdp_media_get_format(media, i), map ? map : "");
    }
    puts("");
    gst_sdp_media_free(media);
}

int main(void) {
    gst_init(NULL, NULL);
    guint major, minor, micro, nano;
    gst_version(&major, &minor, &micro, &nano);
    printf("%u.%u.%u\n", major, minor, micro);
    for (guint reverse = 0; reverse < 2; ++reverse) {
        GstCaps *caps = gst_caps_new_empty();
        for (guint j = 0; j < 2; ++j) {
            guint i = j ^ reverse;
            gst_caps_append_structure(caps, gst_structure_new("application/x-unknown",
                "media", G_TYPE_STRING, "audio", "clock-rate", G_TYPE_INT, 48000,
                "encoding-name", G_TYPE_STRING, i ? "TELEPHONE-EVENT" : "OPUS",
                "payload", G_TYPE_INT, i ? 117 : 103, NULL));
        }
        for (guint i = 0; i < gst_caps_get_size(caps); ++i) {
            gint value;
            if (!gst_structure_get_int(gst_caps_get_structure(caps, i), "payload", &value))
                return 2;
            printf("%s%d", i ? "\t" : "", value);
        }
        puts("");
        measure(caps, FALSE);
        measure(caps, TRUE);
        gst_caps_unref(caps);
    }
    return 0;
}
