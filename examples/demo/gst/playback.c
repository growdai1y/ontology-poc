/* Synthetic boundary examples. No Tizen or GStreamer implementation. */
#include <stdbool.h>

bool demo_set_caps(bool speaker, bool pcm)
{
    return !speaker || pcm;
}

/* Only for the demo's forward, unit-rate segments. */
long demo_segment_render(long pts_ms, long start_ms, long base_ms)
{
    return pts_ms - start_ms + base_ms;
}
