#include "KIM_ESP32S3.h"
#include <stdio.h>
#include <string.h>
#include <strings.h>

Kim1S3::Kim1S3(HardwareSerial& uart, int rx, int tx, int on, int wake)
    : uart_(uart), rx_(rx), tx_(tx), on_(on), wake_(wake),
      powered_(false), crOnly_(false), response_{} {}

void Kim1S3::begin() {
    pinMode(on_, OUTPUT); digitalWrite(on_, LOW);
    pinMode(wake_, OUTPUT); digitalWrite(wake_, LOW);
    pinMode(rx_, INPUT); pinMode(tx_, INPUT);
}

void Kim1S3::wake() {
    digitalWrite(wake_, HIGH);
    delay(50);
    digitalWrite(wake_, LOW);
    delay(20);
}

void Kim1S3::powerOn() {
    if (powered_) return;
    uart_.begin(9600, SERIAL_8N1, rx_, tx_);
    while (uart_.available()) uart_.read();
    digitalWrite(on_, HIGH);
    powered_ = true;
    delay(300);
    wake();
}

void Kim1S3::powerOff() {
    if (!powered_) return;
    uart_.flush();
    digitalWrite(wake_, LOW);
    digitalWrite(on_, LOW);
    uart_.end();
    pinMode(rx_, INPUT); pinMode(tx_, INPUT);
    powered_ = false;
}

void Kim1S3::command(const char* body) {
    // Leave at least 10 ms after the preceding completed command.
    delay(15);
    while (uart_.available()) uart_.read();
    response_[0] = 0;
    uart_.printf("%s%s", body, crOnly_ ? "\r" : "\r\n");
    uart_.flush();
}

bool Kim1S3::readLine(uint32_t started, uint32_t timeout) {
    size_t n = 0;
    bool overflow = false;
    response_[0] = 0;
    while ((uint32_t)(millis() - started) < timeout) {
        while (uart_.available()) {
            int c = uart_.read();
            if (c < 0) break;
            if (c == '\r' || c == '\n') {
                if (n && !overflow) {
                    response_[n] = 0;
                    return true;
                }
                n = 0; overflow = false;
            } else if (n < sizeof(response_) - 1) {
                response_[n++] = (char)c;
            } else {
                overflow = true;
            }
        }
        delay(1);
    }
    response_[0] = 0;
    return false;
}

Kim1S3::Result Kim1S3::query(const char* body, const char* prefix, uint32_t timeout) {
    if (!powered_) return BAD_REPLY;
    command(body);
    uint32_t started = millis();
    while (readLine(started, timeout)) {
        if (!strncmp(response_, "+ERROR", 6)) return ERROR;
        if (!strncmp(response_, prefix, strlen(prefix))) return OK;
    }
    return TIMEOUT;
}

Kim1S3::Result Kim1S3::ping() {
    Result r = query("AT+PING=?", "+OK", 2000);
    if (r != OK) {
        // The upstream SW2 example also supports a CR-only request.
        crOnly_ = !crOnly_;
        wake();
        r = query("AT+PING=?", "+OK", 2000);
    }
    return r;
}

Kim1S3::Result Kim1S3::firmware() {
    return query("AT+FW=?", "+FW=", 2000);
}

Kim1S3::Result Kim1S3::sendData(const uint8_t* data, size_t length) {
    if (!powered_ || !data || length != 20) return BAD_REPLY;
    static const char hex[] = "0123456789ABCDEF";
    char payload[41];
    for (size_t i = 0; i < length; ++i) {
        payload[2*i] = hex[data[i] >> 4];
        payload[2*i+1] = hex[data[i] & 15];
    }
    payload[40] = 0;
    char body[48];
    snprintf(body, sizeof(body), "AT+TX=%s", payload);
    command(body);
    const uint32_t started = millis();
    while (readLine(started, 15000)) {
        if (!strncmp(response_, "+ERROR", 6)) return ERROR;
        // An intermediate +OK is not transmission completion.
        if (!strncmp(response_, "+TX=", 4)) {
            if (strncmp(response_, "+TX=0,", 6)) return ERROR;
            return strcasecmp(response_ + 6, payload) == 0 ? OK : BAD_REPLY;
        }
    }
    // Do not retry: RF transmission may have happened even without a reply.
    return TIMEOUT;
}

const char* Kim1S3::resultName(Result r) {
    switch (r) {
        case OK: return "OK";
        case ERROR: return "ERROR";
        case TIMEOUT: return "TIMEOUT";
        default: return "BAD_REPLY";
    }
}
