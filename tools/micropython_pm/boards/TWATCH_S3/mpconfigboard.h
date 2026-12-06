#ifndef MICROPY_HW_BOARD_NAME
#define MICROPY_HW_BOARD_NAME               "LilyGO T-Watch-S3 (BLE-PM)"
#endif
#define MICROPY_HW_MCU_NAME                 "ESP32S3"

// T-Watch-S3 uses USB-Serial/JTAG for REPL.
#define MICROPY_HW_ENABLE_UART_REPL         (0)

#define MICROPY_HW_I2C0_SCL                 (11)
#define MICROPY_HW_I2C0_SDA                 (10)
