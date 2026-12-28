/* Directly exercise the Tizen audiotp source using Linux GstHarness.
 * No element pool, TV hardware, or speaker is emulated. */
#include <gst/check/gstharness.h>
#include "gstaudiotp.h"
#include <stdio.h>

#define FRAME_SIZE 1920
#define REQUIRE(x) do { if (!(x)) {fprintf(stderr,"probe assertion: %s\n", #x); exit(3);} } while (0)
static int critical, warnings;
static void logging(const gchar *domain, GLogLevelFlags level, const gchar *msg, gpointer user) {
    if (level & G_LOG_LEVEL_CRITICAL) ++critical;
    if (level & G_LOG_LEVEL_WARNING) ++warnings;
    g_log_default_handler(domain,level,msg,user);
}
static void segment(GstHarness *h, double rate) {
    GstSegment seg;
    gst_segment_init(&seg,GST_FORMAT_TIME);
    seg.rate=rate;
    seg.start=rate<0 ? 0 : 5*GST_SECOND;
    seg.stop=10*GST_SECOND;
    seg.position=rate<0 ? seg.stop : seg.start;
    REQUIRE(gst_harness_push_event(h,gst_event_new_segment(&seg)));
}
static GstBuffer *create_buffer(unsigned pts_ms, unsigned char *data) {
    GstBuffer *b=gst_buffer_new_allocate(NULL,FRAME_SIZE,NULL);
    REQUIRE(gst_buffer_fill(b,0,data,FRAME_SIZE)==FRAME_SIZE);
    GST_BUFFER_PTS(b)=pts_ms*GST_MSECOND;
    GST_BUFFER_DURATION(b)=10*GST_MSECOND;
    return b;
}
static int peak(const unsigned char *data,size_t len) {
    int p=0;
    for(size_t i=0;i+1<len;i+=2) {
        int value=(gint16)GST_READ_UINT16_LE(data+i);
        p=MAX(p,abs(value));
    }
    return p;
}
static const char *boolean(int v) { return v ? "true" : "false"; }

int main(int argc,char **argv) {
    if (argc!=2 || (strcmp(argv[1],"plain") && strcmp(argv[1],"flush") && strcmp(argv[1],"muted"))) {
        fputs("usage: probe plain|flush|muted\n",stderr);return 2;
    }
    gst_init(NULL,NULL);
    g_log_set_handler("GStreamer",G_LOG_LEVEL_WARNING|G_LOG_LEVEL_CRITICAL,logging,NULL);
    Gstaudiotp *tp=g_object_new(GST_TYPE_AUDIOTP,NULL);
    GstHarness *h=gst_harness_new_with_element(GST_ELEMENT(tp),"sink","src");
    gst_harness_set_src_caps_str(h,"audio/x-raw,format=S16LE,layout=interleaved,rate=48000,channels=2");
    segment(h,-1.0);
    unsigned char input[FRAME_SIZE];
    for(int i=0;i<FRAME_SIZE;i+=2) GST_WRITE_UINT16_LE(input+i,1200);
    for(int i=0;i<3;i++) REQUIRE(gst_harness_push(h,create_buffer(7000+10*i,input))==GST_FLOW_OK);
    int before=g_queue_get_length(tp->reverse);
    if (g_getenv("PROBE_TRACE")) {
        fprintf(stderr, "After reverse input: critical=%d queue=%d buffer_bytes=", critical, before);
        for (GList *it=tp->reverse->head; it; it=it->next)
            fprintf(stderr, "%zu%s",gst_buffer_get_size(it->data),it->next?",":"");
        fputc('\n',stderr);
    }
    REQUIRE(!gst_harness_buffers_in_queue(h));
    if (strcmp(argv[1],"plain")) {
        REQUIRE(gst_harness_push_event(h,gst_event_new_flush_start()));
        REQUIRE(gst_harness_push_event(h,gst_event_new_flush_stop(TRUE)));
    }
    int at=g_queue_get_length(tp->reverse);
    segment(h,1.0);
    int n=gst_harness_buffers_in_queue(h);
    REQUIRE(n<=3);
    unsigned int pts[3],size[3];
    int empty=0,silent=0;
    for(int i=0;i<n;i++) {
        GstBuffer *b=gst_harness_try_pull(h);
        REQUIRE(b && GST_BUFFER_PTS_IS_VALID(b));
        pts[i]=GST_BUFFER_PTS(b)/GST_MSECOND;
        size[i]=gst_buffer_get_size(b);
        if (!size[i]) ++empty;
        else {
            GstMapInfo mi;
            REQUIRE(gst_buffer_map(b,&mi,GST_MAP_READ));
            if (peak(mi.data,mi.size)==0) ++silent;
            gst_buffer_unmap(b,&mi);
        }
        gst_buffer_unref(b);
    }
    if (!strcmp(argv[1],"muted")) memset(input,0,sizeof(input));
    REQUIRE(gst_harness_push(h,create_buffer(5000,input))==GST_FLOW_OK);
    REQUIRE(gst_harness_buffers_in_queue(h)==1);
    GstBuffer *out=gst_harness_try_pull(h);
    GstMapInfo data;
    REQUIRE(out && GST_BUFFER_PTS_IS_VALID(out) && gst_buffer_map(out,&data,GST_MAP_READ));
    int in_peak=peak(input,sizeof(input)), out_peak=peak(data.data,data.size);
    int same=data.size==sizeof(input) && memcmp(data.data,input,data.size)==0;
    size_t bytes=data.size;
    unsigned int out_pts=GST_BUFFER_PTS(out)/GST_MSECOND;
    gst_buffer_unmap(out,&data);
    gst_buffer_unref(out);
    gst_harness_teardown(h);
    guint major,minor,micro,nano;
    gst_version(&major,&minor,&micro,&nano);
    printf("{\"mode\":\"%s\",\"queue_before\":%d,\"queue_at_segment\":%d,\"old_count\":%d,"
           "\"old_pts_ms\":[",argv[1],before,at,n);
    for(int i=0;i<n;++i)printf("%s%u",i?",":"",pts[i]);
    printf("],\"old_bytes\":[");
    for(int i=0;i<n;++i)printf("%s%u",i?",":"",size[i]);
    printf("],\"old_empty\":%d,\"old_silent\":%d,\"input_silent\":%s,\"output_silent\":%s,"
           "\"input_bytes\":%d,\"output_bytes\":%zu,\"input_pts_ms\":5000,\"output_pts_ms\":%u,"
           "\"input_peak\":%d,\"output_peak\":%d,\"pcm_equal\":%s,\"critical\":%d,\"warnings\":%d,"
           "\"runtime\":\"%u.%u.%u\"}\n",
           empty,silent,boolean(!in_peak),boolean(bytes&&!out_peak),FRAME_SIZE,bytes,out_pts,
           in_peak,out_peak,boolean(same),critical,warnings,major,minor,micro);
    return 0;
}
