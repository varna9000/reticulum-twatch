import time
from hw.board import TWatchUltra
from hw.co5300 import BLACK, WHITE, CYAN, GREEN, AMBER, DGRAY

b = TWatchUltra()
b.init(init_display=True, init_touch=True)

d = b.display
fb = d.fb

t0 = time.ticks_ms()
fb.fill(BLACK)
fb.fill_rect(0, 0, 410, 56, DGRAY)
fb.text("RETICULUM WATCH ULTRA", 120, 24, CYAN)
fb.rect(20, 80, 370, 140, GREEN)
fb.text("CO5300 410x502 AMOLED", 118, 120, WHITE)
fb.text("1-bit SPI OK!", 150, 150, GREEN)
fb.text("BAT: %d%% (%dmV)" % (b.pmu.battery_percent(), b.pmu.battery_mv()), 125, 185, AMBER)
yr, mo, dy, wd, hr, mn, sc = b.rtc.datetime()
fb.text("RTC: %04d-%02d-%02d %02d:%02d:%02d" % (yr, mo, dy, hr, mn, sc), 100, 260, WHITE)
t_draw = time.ticks_diff(time.ticks_ms(), t0)

t1 = time.ticks_ms()
d.flush()
t_full = time.ticks_diff(time.ticks_ms(), t1)

t2 = time.ticks_ms()
d.flush_rect(0, 240, 410, 48)
t_part = time.ticks_diff(time.ticks_ms(), t2)

print("DRAW_MS:", t_draw, "FULL_FLUSH_MS:", t_full, "PARTIAL_48PX_MS:", t_part)
print("TOUCH_TEST:", b.touch.read_point())
b.buzz_click()
