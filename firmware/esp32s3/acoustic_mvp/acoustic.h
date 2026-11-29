#pragma once
#include <stdint.h>

// One interior/end point per 16 blocks, plus a separate shared boundary.
// Slow envelope smoothing time constant in milliseconds.
#define ACOUSTIC_SLOW_TAU_MS 2500UL

// A raw front uses four consecutive absolute AC samples (three intervals).
#define PULSE_RAW_FRONT_SAMPLES 4U
#define PULSE_RAW_MIN_RISE 12U // ADC counts, first to last sample.
#define PULSE_FLOOR_BLOCKS 15U // Causal median of preceding block RMS values.
#define PULSE_PEAK_HISTORY 63U // History of local raw-peak excesses.
#define PULSE_PEAK_MIN_HISTORY 8U // Warmup before applying the second floor.
#define PULSE_FLOOR_FACTOR_PERCENT 195U // 195% = 1.95 times RMS floor.
#define PULSE_FLOOR_MARGIN 8U // ADC counts.
#define PULSE_MIN_THRESHOLD 16U
#define PULSE_MIN_DURATION_MS 32U // Minimum run of qualifying blocks.
#define PULSE_MIN_DECAY_MS 16U // Minimum support after the peak block.
#define PULSE_MAX_DURATION_MS 512U
static_assert(PULSE_RAW_FRONT_SAMPLES == 4U, "Raw front uses exactly four samples");
static_assert(PULSE_FLOOR_BLOCKS >= 3U && PULSE_FLOOR_BLOCKS <= 31U && PULSE_FLOOR_BLOCKS % 2U == 1U, "Floor window must be odd, 3..31 blocks");
static_assert(PULSE_PEAK_HISTORY >= 3U && PULSE_PEAK_HISTORY <= 127U && PULSE_PEAK_HISTORY % 2U == 1U, "Peak history must be odd, 3..127 peaks");
static_assert(PULSE_PEAK_MIN_HISTORY >= 1U && PULSE_PEAK_MIN_HISTORY <= PULSE_PEAK_HISTORY, "Invalid peak history warmup");
static_assert(PULSE_MAX_DURATION_MS >= 16U && PULSE_MAX_DURATION_MS <= 4080U && PULSE_MAX_DURATION_MS % 16U == 0U, "Pulse duration must be 16..4080 ms in whole blocks");
static_assert(PULSE_MIN_DURATION_MS >= 16U && PULSE_MIN_DURATION_MS <= PULSE_MAX_DURATION_MS && PULSE_MIN_DURATION_MS % 16U == 0U, "Minimum duration must be in whole blocks");
static_assert(PULSE_MIN_DECAY_MS % 16U == 0U && PULSE_MIN_DECAY_MS < PULSE_MAX_DURATION_MS, "Minimum decay must be in whole blocks and less than maximum duration");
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
    int32_t dc, lp1, lp2;
    uint16_t previous_rms, pulse_floor, rms_history[PULSE_FLOOR_BLOCKS];
    uint16_t raw_history[PULSE_RAW_FRONT_SAMPLES-1U], pulse_raw_peak;
    uint16_t peak_history[PULSE_PEAK_HISTORY], pulse_peak_floor;
    uint16_t previous_raw_peak, older_raw_peak, previous_raw_floor;
    uint8_t peak_history_count, peak_history_write;
    uint8_t rms_history_count, rms_history_write, raw_history_count;
    bool initialized, clipping, active, raw_front_qualified, pulse_rejected;
    AcousticPulse current, best[2];
};

// Initialize once at boot; begin resets only the observation state.
void acoustic_init(AcousticState* state);
bool acoustic_begin(AcousticState* state, uint32_t interval_ms, uint32_t start_ms);
bool acoustic_feed(AcousticState* state, const uint16_t* samples, uint16_t count);
bool acoustic_finish(AcousticState* state, uint8_t* packet);
