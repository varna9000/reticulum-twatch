import gc
import os
import time
from machine import I2C, Pin

print("UNAME:", os.uname())
print("MEM_FREE:", gc.mem_free())

i2c = I2C(0, scl=Pin(2), sda=Pin(3), freq=400000)
print("I2C_SCAN_PRE:", [hex(a) for a in i2c.scan()])

from hw.axp2101 import AXP2101
from hw.xl9555 import XL9555, PIN_DRV_EN, PIN_DISP_EN, PIN_TOUCH_RST, PIN_SD_DETECT
from hw.pcf85063a import PCF85063A
from hw.drv2605 import DRV2605, FX_STRONG_CLICK

pmu = AXP2101(i2c)
print("AXP2101 ID:", hex(pmu.chip_id()))
pmu.init_watch()
time.sleep_ms(50)
print(
    "VBAT_mV:", pmu.battery_mv(),
    "PCT:", pmu.battery_percent(),
    "VBUS_mV:", pmu.vbus_mv(),
    "CHG:", pmu.is_charging(),
)

io = XL9555(i2c)
io.set_output(PIN_DISP_EN, 1)
io.set_output(PIN_DRV_EN, 1)
io.set_output(PIN_TOUCH_RST, 0)
time.sleep_ms(20)
io.write(PIN_TOUCH_RST, 1)
io.set_input(PIN_SD_DETECT)
time.sleep_ms(100)
print("I2C_SCAN_POST:", [hex(a) for a in i2c.scan()])
print("SD_DETECT:", io.read(PIN_SD_DETECT))

rtc = PCF85063A(i2c)
print("RTC:", rtc.datetime())

drv = DRV2605(i2c)
drv.init()
drv.play(FX_STRONG_CLICK)
print("HAPTIC_OK")
