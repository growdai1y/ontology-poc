/* Included only by the isolated copy of probe.c. No plugin source edits. */
#include <dlfcn.h>
#include <stdint.h>

static const char *phase = "setup";
static unsigned records, dropped, hits;
static GThread *owner;

/* Only gstaudiotp.o is compiled with -finstrument-functions. The synchronous
 * probe has no streaming threads. Keep process addresses out of the report. */
void __cyg_profile_func_enter(void *fn, void *caller) {
    Dl_info info;
    if (!owner || g_thread_self() != owner || ++hits > 2048 || !dladdr(fn, &info))
        abort();
    /* On this Linux build the return PC points after the call. Only resolve
     * call sites in this same PIE. Do not label callers in shared libraries. */
    uintptr_t base = (uintptr_t)info.dli_fbase;
    uintptr_t from = 0;
    if (dladdr(caller, &info) && base == (uintptr_t)info.dli_fbase)
        from = (uintptr_t)caller - 1 - base;
    fprintf(stderr, "H\t%s\t%zx\t%zx\n", phase, (size_t)((uintptr_t)fn - base), (size_t)from);
}

void __cyg_profile_func_exit(void *fn, void *caller) {}

static void library(const char *symbol) {
    Dl_info info;
    if (!dladdr(dlsym(RTLD_DEFAULT, symbol), &info))
        abort();
    fprintf(stderr, "L\t%s\t%s\n", symbol, info.dli_fname);
}

/* Base64 transports arbitrary message bytes including tabs and newlines.
 * No text from the log is interpreted as a format or executable input. */
static void record(const char *kind, const char *file, int line, const char *function,
                   const char *category, const char *level, const char *id, const char *text) {
    if (owner != g_thread_self())
        abort();
    if (records >= 149) {
        ++dropped;
        return;
    }
    GstClockTime t = gst_util_get_timestamp();
    if (strlen(text) > 2048 || (id && strlen(id) > 256))
        abort();
    gchar *body = g_base64_encode((const guchar *)text, strlen(text));
    gchar *object = g_base64_encode((const guchar *)(id ? id : ""), id ? strlen(id) : 0);
    fprintf(stderr, "E\t%u\t%" G_GUINT64_FORMAT "\t%s\t%s\t%s\t%d\t%s\t%s\t%s\t%s\t%s\n",
            ++records, t, phase, kind, file, line, function, category, level, object, body);
    g_free(object);
    g_free(body);
}

static void gst_record(GstDebugCategory *cat, GstDebugLevel level, const gchar *file,
                       const gchar *function, gint line, GObject *obj, GstDebugMessage *msg,
                       gpointer data) {
    const char *base = strrchr(file, '/');
    base = base ? base + 1 : file;
    if (strcmp(base, "gstaudiotp.c")) {
        if (!strcmp(phase, "setup") || !strcmp(phase, "teardown"))
            return;
        if (!strcmp(base, "gstpad.c")) {
            if (!strstr(function, "chain_data") && !strstr(function, "push_event") &&
                !strstr(function, "send_event") && !strstr(function, "push_data"))
                return;
        } else if (!strcmp(base, "gstbuffer.c")) {
            if (strcmp(function, "gst_buffer_new_allocate") && strcmp(function, "gst_buffer_copy_into")
                && strcmp(function, "gst_buffer_resize_range") && strcmp(function, "gst_buffer_new"))
                return;
        } else {
            return;
        }
    }
    record("gst", base, line, function, gst_debug_category_get_name(cat),
           gst_debug_level_get_name(level), gst_debug_message_get_id(msg), gst_debug_message_get(msg));
}

static void start_recording(void) {
    owner = g_thread_self();
    library("gst_init");
    library("gst_harness_new_with_element");
    gst_debug_remove_log_function(gst_debug_log_default);
    gst_debug_add_log_function(gst_record, NULL, NULL);
    gst_debug_set_threshold_from_string(
        "*:0,audiotp:6,GST_SCHEDULING:6,GST_EVENT:6,GST_PADS:6,GST_BUFFER:6", TRUE);
    gst_debug_set_active(TRUE);
}

/* Independent reverse-only trials. Do not send a forward SEGMENT or PCM.
 * Observe EOS on the consuming side, not just a successful push_event. */
static int saw_eos(GstHarness *h) {
    int received = 0;
    GstEvent *e;
    while ((e = gst_harness_try_pull_event(h))) {
        received += GST_EVENT_TYPE(e) == GST_EVENT_EOS;
        gst_event_unref(e);
    }
    return received;
}

static void reverse_summary(const char *mode, int before, int after, int eos_seen, int n,
                            const unsigned *pts, const unsigned *sizes, int empty, int silent,
                            int errors, int warnings) {
    guint major, minor, micro, nano;
    gst_version(&major, &minor, &micro, &nano);
    printf("{\"mode\":\"%s\",\"no_forward_pcm\":true,\"queue_before\":%d,"
           "\"queue_at_segment\":null,\"queue_at_%s\":%d,\"queue_after_%s\":%d,"
           "\"eos_seen\":%d,\"old_count\":%d,\"old_pts_ms\":[",
           mode, before, mode, before, mode, after, eos_seen, n);
    for (int i = 0; i < n; ++i) printf("%s%u", i ? "," : "", pts[i]);
    printf("],\"old_bytes\":[");
    for (int i = 0; i < n; ++i) printf("%s%u", i ? "," : "", sizes[i]);
    printf("],\"old_empty\":%d,\"old_silent\":%d,\"input_silent\":null,\"output_silent\":null,"
           "\"input_bytes\":0,\"output_bytes\":0,\"input_pts_ms\":null,\"output_pts_ms\":null,"
           "\"input_peak\":null,\"output_peak\":null,\"pcm_equal\":null,\"critical\":%d,"
           "\"warnings\":%d,\"runtime\":\"%u.%u.%u\"}\n",
           empty, silent, errors, warnings, major, minor, micro);
}
