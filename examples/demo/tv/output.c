/* Synthetic TV Extension boundary examples. No device I/O. */
#include <stdbool.h>

struct demo_output {
    bool selected;
    bool pcm_ready;
};

void demo_on_route_selected(struct demo_output *out)
{
    out->selected = true;
}

const char *demo_audio_render(const struct demo_output *out)
{
    return out->selected && out->pcm_ready ? "accepted" : "format pending";
}

long demo_caption_render(long input_ms, long correction_ms)
{
    return input_ms + correction_ms;
}
