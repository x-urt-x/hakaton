#pragma once
#include <Arduino.h>

// ESP32-S3 transport subset adapted from Kineis/KIM_Arduino_Library (MIT).
// KIM1 SW2.x, hardware UART, no SoftwareSerial.
class Kim1S3 {
public:
    enum Result { OK, ERROR, TIMEOUT, BAD_REPLY };
    Kim1S3(HardwareSerial& uart, int rx, int tx, int on, int wake);
    void begin();
    void powerOn();
    void powerOff();
    Result ping();
    Result firmware();
    Result sendData(const uint8_t* data, size_t length);
    const char* response() const { return response_; }
    static const char* resultName(Result r);
private:
    HardwareSerial& uart_;
    int rx_, tx_, on_, wake_;
    bool powered_, crOnly_;
    char response_[128];
    void wake();
    void command(const char* body);
    bool readLine(uint32_t started, uint32_t timeout);
    Result query(const char* body, const char* prefix, uint32_t timeout);
};
