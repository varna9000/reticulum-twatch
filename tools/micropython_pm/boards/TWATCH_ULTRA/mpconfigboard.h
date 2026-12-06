#ifndef MICROPY_HW_BOARD_NAME
#define MICROPY_HW_BOARD_NAME               "LilyGO T-Watch Ultra (BLE-PM)"
#endif
#define MICROPY_HW_MCU_NAME                 "ESP32S3"

// T-Watch Ultra uses USB-Serial/JTAG for REPL; GPIO44 (U0RXD) is connected to GNSS.
#define MICROPY_HW_ENABLE_UART_REPL         (0)

#define MICROPY_HW_I2C0_SCL                 (2)
#define MICROPY_HW_I2C0_SDA                 (3)
