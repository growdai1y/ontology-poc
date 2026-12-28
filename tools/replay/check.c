/* Evaluation only. Re-feed a server response to the installed registry. */
#include <gst/base/gsttypefindhelper.h>
#include <stdio.h>
int main(void) {
  guint8 data[64];
  size_t n = fread(data, 1, sizeof(data), stdin);
  if (!n || n == sizeof(data) || ferror(stdin)) return 2;
  gst_init(NULL, NULL);
  GstTypeFindProbability p = GST_TYPE_FIND_NONE;
  GstCaps *caps = gst_type_find_helper_for_data(NULL, data, n, &p);
  gchar *text = caps ? gst_caps_to_string(caps) : g_strdup("NULL");
  printf("%s\t%d\n", text, p);
  g_free(text);
  if (caps) gst_caps_unref(caps);
  FILE *maps = fopen("/proc/self/maps", "r");
  char row[4096];
  if (!maps) return 3;
  while (fgets(row, sizeof(row), maps)) {
    char *path = strchr(row, '/');
    if (path && strstr(path, "/libgsttypefindfunctions.so") && strstr(row, "r-xp")) {
      printf("%s", path);
      fclose(maps);
      return 0;
    }
  }
  fclose(maps);
  return 4;
}
