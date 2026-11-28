#pragma once
#include <stdint.h>

// One interior/end point per 16 blocks, plus a separate shared boundary.
// Slow envelope smoothing time constant in milliseconds.
#define ACOUSTIC_SLOW_TAU_MS 2500UL
#ifndef ACOUSTIC_MAX_POINTS
#ifdef ARDUINO
#define ACOUSTIC_MAX_POINTS 235
#else
#define ACOUSTIC_MAX_POINTS 704
#endif
#endif

// One state per physical or simulated device. No heap is required on AVR.
struct AcousticPulse {
    uint16_t time, duration, attack, decay;
    uint16_t rms;
    uint8_t freq, low, mid;
};

struct AcousticState {
    uint8_t envelope[ACOUSTIC_MAX_POINTS], group[16];
    uint16_t points, blocks, pulse_count, pulse_start, last_peak, last_period, first_peak;
    uint8_t group_count, group_write, start_level, last_level;
    bool boundary_ready;
    uint16_t smooth_q8; // Persistent slow level in Q8 fixed-point.
    uint32_t interval, start, samples_seen, sum_period, sum_jitter, sum_level, sum_duration;
    uint32_t band_sum[3];
    int32_t dc, lp1, lp2, baseline;
    bool initialized, clipping, active, rejecting;
    AcousticPulse current, best[2];
};

// Initialize once at boot; begin resets only the observation state.
void acoustic_init(AcousticState* state);
bool acoustic_begin(AcousticState* state, uint32_t interval_ms, uint32_t start_ms);
bool acoustic_feed(AcousticState* state, const uint16_t* samples, uint16_t count);
bool acoustic_finish(AcousticState* state, uint8_t* packet);
