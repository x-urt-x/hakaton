#include <Arduino.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "KIM_ESP32S3.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "esp_adc/adc_continuous.h"
#include "esp_timer.h"
#include "acoustic.h"

#define MIC_PIN 1
#define RTC_CLK 5
#define RTC_DAT 6
#define RTC_RST 7
// KIM1 SW2.x shield, pin directions relative to ESP32-S3.
#define USER_INT_KIM 15
#define ON_OFF_KIM 16
#define RX_KIM 18
#define TX_KIM 17

#define USE_RTC 1
#define RTC_SYNC_FROM_USB 0
#define MIC_TEST 0
#define PROFILE 1

#define MODE_SERIAL 1
#define MODE_KINEIS 2
#define MODE_BOTH   3
#define OUTPUT_MODE MODE_BOTH

#if OUTPUT_MODE < MODE_SERIAL || OUTPUT_MODE > MODE_BOTH
#error Invalid OUTPUT_MODE
#endif
#define USB_PACKETS ((OUTPUT_MODE & MODE_SERIAL) != 0)
#define KIM_PACKETS ((OUTPUT_MODE & MODE_KINEIS) != 0 && !MIC_TEST)
#if OUTPUT_MODE == MODE_KINEIS && !USE_RTC && !MIC_TEST
#error MODE_KINEIS requires RTC for standalone operation
#endif

#if USE_RTC
#include <Ds1302.h>
static Ds1302 rtc(RTC_RST, RTC_CLK, RTC_DAT);
#endif

static constexpr uint32_t SAMPLE_RATE = 8000;
static constexpr uint16_t BLOCK_SIZE = 128;
static constexpr uint32_t INTERVAL_MS = 60000;
static constexpr uint32_t BLOCKS_PER_INTERVAL = INTERVAL_MS / 16;
static_assert(MIC_PIN == 1, "Update ADC channel when changing MIC_PIN");
static_assert(INTERVAL_MS % 16 == 0, "Use an interval divisible by 16 ms");
static_assert((INTERVAL_MS + 255) / 256 <= ACOUSTIC_MAX_POINTS, "Envelope capacity exceeded");

static adc_continuous_handle_t adc = nullptr;
static volatile bool adcOverflow = false;
static adc_digi_output_data_t dmaData[BLOCK_SIZE];
static uint16_t samples[BLOCK_SIZE];
static uint16_t sampleCount = 0;
static uint32_t blockCount = 0;
static uint32_t utcHourMs = 0;
static uint32_t maxFeedUs = 0;
static uint32_t maxFinishUs = 0;
static int64_t intervalStartedUs = 0;
static AcousticState state;
static uint8_t packet[20];

#if KIM_PACKETS
struct KimPacket { uint8_t bytes[20]; };
struct KimLog { char text[192]; };
static QueueHandle_t kimQueue = nullptr;
static QueueHandle_t kimLogQueue = nullptr;
static Kim1S3 kim(Serial1, RX_KIM, TX_KIM, ON_OFF_KIM, USER_INT_KIM);

static void kimLog(const char* stage, Kim1S3::Result result) {
    KimLog log = {};
    snprintf(log.text, sizeof(log.text), "KIM_%s status=%s reply=%s", stage,
             Kim1S3::resultName(result), kim.response());
    xQueueSend(kimLogQueue, &log, 0);
}

static void kimTask(void*) {
    kim.begin();
    kim.powerOn();
    Kim1S3::Result result = kim.ping();
    kimLog("PING", result);
    if (result == Kim1S3::OK) kimLog("FW", kim.firmware());
    kim.powerOff();
    int64_t lastTxUs = -1;
    KimPacket pending;
    for (;;) {
        if (xQueueReceive(kimQueue, &pending, portMAX_DELAY) != pdTRUE) continue;
        kim.powerOn();
        result = kim.ping();
        if (result == Kim1S3::OK) {
            // Wait after initialization so its cost does not accumulate each period.
            while (lastTxUs >= 0 && esp_timer_get_time() - lastTxUs < 60000000LL)
                vTaskDelay(pdMS_TO_TICKS(10));
            lastTxUs = esp_timer_get_time();
            result = kim.sendData(pending.bytes, sizeof(pending.bytes));
            kimLog("TX", result);
        } else {
            kimLog("PING", result);
        }
        kim.powerOff();
    }
}

static void initKim() {
    kimQueue = xQueueCreate(1, sizeof(KimPacket));
    kimLogQueue = xQueueCreate(8, sizeof(KimLog));
    if (!kimQueue || !kimLogQueue ||
        xTaskCreatePinnedToCore(kimTask, "kim1", 4096, nullptr, 1, nullptr, 0) != pdPASS) {
        Serial.printf("KIM_INIT_ERROR\n");
        if (kimQueue) vQueueDelete(kimQueue);
        if (kimLogQueue) vQueueDelete(kimLogQueue);
        kimQueue = nullptr; kimLogQueue = nullptr;
    }
}

static void queueKimPacket() {
    KimPacket job;
    memcpy(job.bytes, packet, sizeof(job.bytes));
    if (!kimQueue || xQueueSend(kimQueue, &job, 0) != pdTRUE)
        Serial.printf("KIM_QUEUE_FULL_OR_DISABLED\n");
}

static void pollKimLogs() {
    KimLog log;
    if (kimLogQueue && xQueueReceive(kimLogQueue, &log, 0) == pdTRUE)
        Serial.printf("%s\n", log.text);
}
#endif

static bool IRAM_ATTR onOverflow(adc_continuous_handle_t, const adc_continuous_evt_data_t*, void*) {
    adcOverflow = true;
    return false;
}

static bool checkAdc(esp_err_t err, const char* stage) {
    if (err == ESP_OK) return true;
    Serial.printf("ADC_ERROR stage=%s err=%s\n", stage, esp_err_to_name(err));
    return false;
}

static void stopAdc() {
    if (adc) {
        adc_continuous_stop(adc);
        adc_continuous_deinit(adc);
        adc = nullptr;
    }
}

static bool configureAdc() {
    adc_continuous_handle_cfg_t handleCfg = {};
    handleCfg.max_store_buf_size = 16384;
    handleCfg.conv_frame_size = sizeof(dmaData);
    if (!checkAdc(adc_continuous_new_handle(&handleCfg, &adc), "new_handle")) return false;

    adc_digi_pattern_config_t pattern = {};
    pattern.atten = ADC_ATTEN_DB_12;
    pattern.channel = ADC_CHANNEL_0;
    pattern.unit = ADC_UNIT_1;
    pattern.bit_width = ADC_BITWIDTH_12;

    adc_continuous_config_t cfg = {};
    cfg.sample_freq_hz = SAMPLE_RATE;
    cfg.conv_mode = ADC_CONV_SINGLE_UNIT_1;
    cfg.format = ADC_DIGI_OUTPUT_FORMAT_TYPE2;
    cfg.pattern_num = 1;
    cfg.adc_pattern = &pattern;
    if (!checkAdc(adc_continuous_config(adc, &cfg), "config")) return false;

    adc_continuous_evt_cbs_t callbacks = {};
    callbacks.on_pool_ovf = onOverflow;
    return checkAdc(adc_continuous_register_event_callbacks(adc, &callbacks, nullptr), "callbacks");
}

#if USE_RTC
static bool validRtc(const Ds1302::DateTime& t) {
    return t.year >= 24 && t.year <= 99 && t.month >= 1 && t.month <= 12 &&
           t.day >= 1 && t.day <= 31 && t.hour < 24 && t.minute < 60 &&
           t.second < 60 && t.dow >= 1 && t.dow <= 7;
}

static void syncRtcFromUsb() {
    // Host sends UTC: YY MM DD hh mm ss weekday (Monday=1).
    char line[64];
    size_t n = 0;
    uint32_t lastRequest = millis() - 1000;
    for (;;) {
        if (millis() - lastRequest >= 1000) {
            Serial.printf("RTC?\n");
            lastRequest = millis();
        }
        while (Serial.available()) {
            const char c = (char)Serial.read();
            if (c == '\r') continue;
            if (c == '\n') {
                line[n] = 0;
                unsigned y, mo, d, h, mi, s, dow;
                if (sscanf(line, "%u %u %u %u %u %u %u", &y, &mo, &d, &h, &mi, &s, &dow) == 7 &&
                    y >= 24 && y <= 99 && mo >= 1 && mo <= 12 && d >= 1 && d <= 31 &&
                    h < 24 && mi < 60 && s < 60 && dow >= 1 && dow <= 7) {
                    Ds1302::DateTime t = {};
                    t.year = y; t.month = mo; t.day = d; t.hour = h;
                    t.minute = mi; t.second = s; t.dow = dow;
                    rtc.setDateTime(&t);
                    Serial.printf("RTC_SET UTC\n");
                    return;
                }
                n = 0;
            } else if (n < sizeof(line) - 1) line[n++] = c;
            else n = 0;
        }
        delay(1);
    }
}

static bool getRtcAnchor(uint32_t& hourMs, int64_t& anchorUs) {
    Ds1302::DateTime previous = {}, now = {};
    if (rtc.isHalted()) return false;
    rtc.getDateTime(&previous);
    if (!validRtc(previous)) return false;
    const uint32_t started = millis();
    // Observe an RTC second transition instead of assuming fractional seconds.
    while (millis() - started < 1800) {
        delay(2);
        rtc.getDateTime(&now);
        if (!validRtc(now)) return false;
        if (now.second != previous.second) {
            anchorUs = esp_timer_get_time();
            hourMs = ((uint32_t)now.minute * 60 + now.second) * 1000;
            Serial.printf("RTC_UTC %04u-%02u-%02u %02u:%02u:%02u\n",
                          (unsigned)now.year + 2000, (unsigned)now.month, (unsigned)now.day,
                          (unsigned)now.hour, (unsigned)now.minute, (unsigned)now.second);
            return true;
        }
    }
    return false;
}
#endif

static void getHostAnchor(uint32_t& hourMs, int64_t& anchorUs) {
    char line[16]; size_t n = 0;
    uint32_t lastRequest = millis() - 1000;
    for (;;) {
        if (millis() - lastRequest >= 1000) {
            Serial.printf("TIME?\n"); lastRequest = millis();
        }
        while (Serial.available()) {
            const char c = (char)Serial.read();
            if (c == '\r') continue;
            if (c == '\n') {
                line[n] = 0;
                char* end = nullptr;
                unsigned long value = strtoul(line, &end, 10);
                if (n && !*end && value < 3600000UL) {
                    hourMs = value; anchorUs = esp_timer_get_time(); return;
                }
                n = 0;
            } else if (c >= '0' && c <= '9' && n < sizeof(line)-1) line[n++] = c;
            else n = 0;
        }
        delay(1);
    }
}

static bool startObservationStream() {
    stopAdc();
    if (!configureAdc()) { stopAdc(); return false; }
    uint32_t anchorMs = 0;
    int64_t anchorUs = 0;
#if !MIC_TEST
#if USE_RTC
    if (!getRtcAnchor(anchorMs, anchorUs)) {
        #if OUTPUT_MODE == MODE_KINEIS
        Serial.printf("RTC_INVALID_OR_STOPPED; set UTC before standalone operation\n");
        stopAdc(); return false;
#else
        Serial.printf("RTC_INVALID_OR_STOPPED; using host time\n");
        getHostAnchor(anchorMs, anchorUs);
#endif
    }
#else
    getHostAnchor(anchorMs, anchorUs);
#endif
#endif
    acoustic_init(&state);
    sampleCount = 0; blockCount = 0; maxFeedUs = 0; maxFinishUs = 0;
    adcOverflow = false;
    if (!checkAdc(adc_continuous_start(adc), "start")) { stopAdc(); return false; }
    intervalStartedUs = esp_timer_get_time();
#if !MIC_TEST
    utcHourMs = (anchorMs + (uint32_t)((intervalStartedUs - anchorUs) / 1000)) % 3600000UL;
    if (!acoustic_begin(&state, INTERVAL_MS, utcHourMs)) { stopAdc(); return false; }
#endif
    Serial.printf("READY fs=%lu block=%u interval=%lu ms\n", (unsigned long)SAMPLE_RATE,
                  (unsigned)BLOCK_SIZE, (unsigned long)INTERVAL_MS);
    return true;
}

static void printPacket() {
    static const char hex[] = "0123456789ABCDEF";
    char line[42];
    for (uint8_t i = 0; i < 20; ++i) {
        line[2*i] = hex[packet[i] >> 4]; line[2*i+1] = hex[packet[i] & 15];
    }
    line[40] = '\n'; line[41] = 0;
    Serial.printf("%s", line);
}

#if MIC_TEST
static uint32_t testSum = 0, testEnergy = 0, testN = 0, testClip = 0;
static uint16_t testMin = 1023, testMax = 0;
static void diagnosticBlock() {
    for (uint16_t i = 0; i < BLOCK_SIZE; ++i) {
        uint16_t x = samples[i];
        testSum += x; testEnergy += (uint32_t)x*x; ++testN;
        if (x < testMin) testMin = x;
        if (x > testMax) testMax = x;
        if (x == 0 || x == 1023) ++testClip;
    }
    if (testN >= 768) {
        float mean = (float)testSum/testN;
        float var = (float)testEnergy/testN-mean*mean;
        float rms = sqrtf(var > 0 ? var : 0);
        float peak = fmaxf(mean-testMin, testMax-mean);
        Serial.printf("rms:%.2f peak:%.2f bias:%.2f clip:%lu\n", rms, peak, mean, (unsigned long)testClip);
        testSum = testEnergy = testN = testClip = 0; testMin = 1023; testMax = 0;
    }
}
#endif

static bool processBlock() {
#if MIC_TEST
    diagnosticBlock();
#else
    int64_t before = esp_timer_get_time();
    if (!acoustic_feed(&state, samples, BLOCK_SIZE)) {
        Serial.printf("PROCESSOR_FEED_ERROR\n"); return false;
    }
    uint32_t elapsed = (uint32_t)(esp_timer_get_time() - before);
    if (elapsed > maxFeedUs) maxFeedUs = elapsed;
    ++blockCount;
    if (adcOverflow) return false;
    if (blockCount == BLOCKS_PER_INTERVAL) {
        before = esp_timer_get_time();
        if (!acoustic_finish(&state, packet)) {
            Serial.printf("PROCESSOR_FINISH_ERROR\n"); return false;
        }
        maxFinishUs = (uint32_t)(esp_timer_get_time() - before);
        if (adcOverflow) return false;
#if USB_PACKETS
        printPacket();
#endif
#if KIM_PACKETS
        queueKimPacket();
#endif
#if PROFILE
        uint32_t wallMs = (uint32_t)((esp_timer_get_time() - intervalStartedUs)/1000);
        Serial.printf("PROFILE blocks=%lu max_feed_us=%lu finish_us=%lu wall_ms=%lu\n",
                      (unsigned long)blockCount, (unsigned long)maxFeedUs,
                      (unsigned long)maxFinishUs, (unsigned long)wallMs);
#endif
        intervalStartedUs = esp_timer_get_time();
        utcHourMs = (utcHourMs + INTERVAL_MS) % 3600000UL;
        blockCount = 0; maxFeedUs = 0;
        if (!acoustic_begin(&state, INTERVAL_MS, utcHourMs)) return false;
    }
#endif
    return true;
}

static void recover(const char* reason) {
    Serial.printf("STREAM_RESET reason=%s block=%lu max_feed_us=%lu\n", reason,
                  (unsigned long)blockCount, (unsigned long)maxFeedUs);
    stopAdc();
#if MIC_TEST
    testSum = testEnergy = testN = testClip = 0; testMin = 1023; testMax = 0;
#endif
    while (!startObservationStream()) delay(1000);
}

void setup() {
    Serial.begin(115200);
    delay(300);
#if USE_RTC && !MIC_TEST
    rtc.init();
    Ds1302::DateTime t = {};
    rtc.getDateTime(&t);
#if OUTPUT_MODE == MODE_KINEIS
    if (RTC_SYNC_FROM_USB) syncRtcFromUsb();
#else
    if (RTC_SYNC_FROM_USB || rtc.isHalted() || !validRtc(t)) syncRtcFromUsb();
#endif
#endif
    Serial.printf("OUTPUT_MODE=%d\n", OUTPUT_MODE);
#if KIM_PACKETS
    initKim();
#endif
    while (!startObservationStream()) delay(1000);
}

void loop() {
#if KIM_PACKETS
    pollKimLogs();
#endif
    if (adcOverflow) { recover("ADC_OVERRUN"); return; }
    uint32_t bytesRead = 0;
    esp_err_t err = adc_continuous_read(adc, (uint8_t*)dmaData, sizeof(dmaData), &bytesRead, 100);
    if (adcOverflow || err == ESP_ERR_INVALID_STATE) { recover("ADC_OVERRUN"); return; }
    if (err == ESP_ERR_TIMEOUT) { recover("ADC_TIMEOUT"); return; }
    if (!checkAdc(err, "read")) { recover("ADC_READ_ERROR"); return; }
    if (bytesRead % sizeof(adc_digi_output_data_t)) { recover("ADC_FRAME_ERROR"); return; }
    for (uint32_t i = 0; i < bytesRead / sizeof(adc_digi_output_data_t); ++i) {
        if (adcOverflow) { recover("ADC_OVERRUN"); return; }
        const adc_digi_output_data_t& raw = dmaData[i];
        if (raw.type2.unit != ADC_UNIT_1 || raw.type2.channel != ADC_CHANNEL_0) {
            recover("ADC_CHANNEL_ERROR"); return;
        }
        // Preserve the shared DSP input range (0..1023).
        samples[sampleCount++] = (uint16_t)(raw.type2.data >> 2);
        if (sampleCount == BLOCK_SIZE) {
            sampleCount = 0;
            if (!processBlock()) { recover(adcOverflow ? "ADC_OVERRUN" : "DSP_ERROR"); return; }
        }
    }
}
