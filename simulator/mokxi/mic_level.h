// INMP441 samples to the 0..4095 scale that plant_mic_sample() expects (resting level 2048).
#include <stdint.h>
#include <stdlib.h>
#define MIC_RATE 16000        // samples a second
#define MIC_CHUNK 16          // 1 ms of sound
#define MIC_SHIFT 18          // lower number = more sensitive to claps

// Returns the loudest point of one chunk. dc is the mic's resting level and is followed slowly.
static uint16_t mic_level(const int32_t *raw, int n, float *dc) {
  float loud = 0;
  for (int i = 0; i < n; i++) {
    float x = (float)(raw[i] >> MIC_SHIFT);
    float d = x - *dc;
    *dc += d * 0.001f;
    if (d > loud || -d > loud) loud = d < 0 ? -d : d;
  }
  float v = 2048.0f + loud;
  return v > 4095.0f ? 4095 : (uint16_t)v;
}
