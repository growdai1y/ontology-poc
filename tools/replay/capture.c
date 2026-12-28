/* Collect all categories from the playing process through its first bus endpoint. */
#include <gst/gst.h>
#include <stdio.h>
#include <string.h>
static GMutex lock;
static gboolean done;
static guint64 seq;
static gint frames;
static void got(GstElement *el, GstBuffer *b, GstPad *p, gpointer data) {
  g_atomic_int_inc(&frames);
}
static void record(GstDebugCategory *c, GstDebugLevel level, const char *file,
                   const char *func, gint line, GObject *obj, GstDebugMessage *msg, gpointer userdata) {
  if (level > GST_LEVEL_LOG) return;
  const gchar *id = gst_debug_message_get_id(msg);
  const gchar *txt = gst_debug_message_get(msg);
  gchar *a = g_base64_encode((guchar*)(id?id:""),id?strlen(id):0);
  gchar *b = g_base64_encode((guchar*)txt,strlen(txt));
  g_mutex_lock(&lock);
  if (!done) {
    printf("E\t%" G_GUINT64_FORMAT "\t%" G_GUINT64_FORMAT "\t%p\t%s\t%s\t%s\t%d\t%s\t%s\t%s\n",
      ++seq, gst_util_get_timestamp(), (void*)g_thread_self(),gst_debug_level_get_name(level),
      gst_debug_category_get_name(c),file,line,func,a,b);
  }
  g_mutex_unlock(&lock);
  g_free(a);
  g_free(b);
}
int main(int argc, char **argv) {
  if(argc!=2 || !g_str_has_prefix(argv[1],"http://127.0.0.1:")) return 2;
  gst_init(NULL,NULL);
  GstElement *play=gst_element_factory_make("playbin3",NULL);
  GstElement *v=gst_element_factory_make("fakesink",NULL);
  GstElement *t=gst_element_factory_make("fakesink",NULL);
  if (!play || !v || !t) return 3;
  g_object_set(v,"sync",FALSE,"signal-handoffs",TRUE,NULL);
  g_object_set(t,"sync",FALSE,NULL);
  g_signal_connect(v,"handoff",G_CALLBACK(got),NULL);
  g_object_set(play,"uri",argv[1],"video-sink",v,"text-sink",t,NULL);
  GstBus *bus=gst_element_get_bus(play);
  gst_debug_remove_log_function(gst_debug_log_default);
  gst_debug_add_log_function(record,NULL,NULL);
  gst_debug_set_active(TRUE);
  gst_debug_set_default_threshold(GST_LEVEL_LOG);
  gst_element_set_state(play,GST_STATE_PLAYING);
  GstMessage *m=gst_bus_timed_pop_filtered(bus,15*GST_SECOND,GST_MESSAGE_EOS|GST_MESSAGE_ERROR);
  g_mutex_lock(&lock);
  done=TRUE;
  g_mutex_unlock(&lock);
  gst_debug_set_active(FALSE);
  if (!m) return 4;
  if (GST_MESSAGE_TYPE(m)==GST_MESSAGE_ERROR) {
    GError *err=NULL;
    gst_message_parse_error(m,&err,NULL);
    printf("END\terror\t%d\t%s\t%s\n",g_atomic_int_get(&frames),GST_OBJECT_NAME(m->src),err->message);
    g_error_free(err);
  } else printf("END\teos\t%d\t-\t-\n",g_atomic_int_get(&frames));
  printf("V\t%s\n",gst_version_string());
  FILE *f=fopen("/proc/self/maps","r");
  if (!f) return 5;
  char row[4096];
  while (fgets(row,sizeof(row),f)) {
    char *path=strchr(row,'/');
    if (path && strstr(path,"/libgst") && strstr(row,"r-xp")) printf("L\t%s",path);
  }
  fclose(f);
  gst_element_set_state(play,GST_STATE_NULL);
  gst_message_unref(m);
  gst_object_unref(bus);
  gst_object_unref(play);
  return 0;
}
