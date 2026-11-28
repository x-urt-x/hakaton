ARCHIVE: Original documentation. For current paths and launch commands see repository README.md.

ESP32-S3-DevKitC-1 / USB + KIM1 MVP

Open firmware/acoustic_mvp/acoustic_mvp.ino in Arduino IDE.
Arduino-ESP32 3.x, ESP32S3 Dev Module, CPU 240 MHz.
UART USB connector: USB CDC On Boot = Disabled. Serial = 115200.
Install Ds1302 by Rafa Couto. No external KIM library install is required.
KIM_ESP32S3.h/.cpp implement the KIM1 SW2.x transport subset of the official
MIT-licensed library. They are local sketch files, not a full API-compatible fork.
Upstream: https://github.com/Kineis/KIM_Arduino_Library
Source license included in KIM_LICENSE.txt.

OUTPUT_MODE in acoustic_mvp.ino:
MODE_SERIAL = 1: USB packets only; no KIM UART or GPIO initialization.
MODE_KINEIS = 2: KIM1 packets only; USB diagnostic logs remain available.
MODE_BOTH = 3 (default): same 20-byte payload on both interfaces.
MIC_TEST=1 overrides packet sending; microphone diagnostics only.

MAX9814: VDD 3V3, GND GND, OUT GPIO1. GAIN as previously wired.
DS1302: VCC 3V3, GND GND, CLK GPIO5, DAT GPIO6, RST/CE GPIO7.
KIM1 Shield: USER_INT GPIO15 (output/wake), ON_OFF GPIO16 (output),
Shield D7 -> GPIO18 (ESP RX), Shield D8 -> GPIO17 (ESP TX).
KIM UART: Serial1, 9600 8N1. Common ground, proper 5V supply for shield,
verify shield signal levels are 3.3V-compatible and connect its antenna
before enabling transmissions. Use only a provisioned, authorized module.
This code does not change module RF settings or flash configuration.

RTC contains UTC. Set RTC_SYNC_FROM_USB=1 once, run read_serial.py or
read_serial_plot.py, then set it back to 0 for standalone operation.
MODE_KINEIS with RTC_SYNC_FROM_USB=0 will not wait for a USB host: if RTC
is invalid it reports the error and retries RTC acquisition without sending.
MODE_SERIAL and MODE_BOTH retain USB synchronization/fallback behavior.

Install Python dependencies: pip install pyserial numpy matplotlib
Close other Serial clients, then python read_serial_plot.py COM3
or python read_serial.py COM3. The viewer receives packets only in modes 1/3.
USB packet format remains 40 HEX characters followed by newline.

KIM task runs separately from acquisition on core 0. One pending packet is
buffered, in addition to the worker's active packet. A full queue drops the
new packet and reports KIM_QUEUE_FULL_OR_DISABLED. No retransmission on error
or timeout; the next observation is handled normally. Minimum 60 seconds
between TX command starts within a boot. Do not reboot to bypass this limit.
The modem is powered down between jobs. Startup PING and FW are diagnostic.
KIM_TX status=OK means modem returned a successful local TX result matching
its original 20-byte payload; this does not confirm satellite/server receipt.
Both raw and standard KIM1 radio formats may pad 20 bytes to 23 bytes.
Receiver must use the first 20 payload bytes when that padding is present.
Do not confuse padding with radio protocol headers; verify actual service output.

ADC continuous driver: 8000 Hz, 12-bit ADC1 ch0 -> 10-bit DSP inputs,
ADC_ATTEN_DB_12 (new Arduino-ESP32 constant), 16384-byte pool.
128 samples/block, 3750 blocks per nominal 60 s observation.
DSP and payload layout unchanged (0/160 bits changed). No pass_by redesign.
RTC and ADC clocks are not phase-locked; previous timing limitations remain.
Hardware UART, shield electrical levels, and actual radio reception untested.
