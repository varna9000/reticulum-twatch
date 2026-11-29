"""Shared byte-swapped RGB565 color palettes for T-Watch Ultra (CO5300) and T-Watch-S3 (ST7789)."""


def rgb565(r, g, b):
    """Return byte-swapped RGB565 value ready for direct SPI DMA."""
    c = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
    return ((c & 0xFF) << 8) | (c >> 8)


# Common pre-swapped colors
BLACK    = rgb565(0, 0, 0)
WHITE    = rgb565(255, 255, 255)
RED      = rgb565(255, 60, 60)
GREEN    = rgb565(60, 230, 110)
BLUE     = rgb565(70, 150, 255)
CYAN     = rgb565(0, 220, 220)
AMBER    = rgb565(255, 185, 40)
GRAY     = rgb565(130, 130, 140)
DGRAY    = rgb565(40, 42, 48)

# Oblivion HUD palette
ICE      = rgb565(135, 235, 255)
TEAL     = rgb565(38, 138, 170)
DIM_HUD  = rgb565(18, 56, 72)
OB_AMBER = rgb565(255, 150, 30)

# Fallout Pip-Boy 3000 CRT phosphor + Vault-Tec accent palette
PIP_HI     = rgb565(205, 255, 215)  # Hot CRT phosphor mint-white (hero digits)
PIP_BRIGHT = rgb565(75, 255, 105)   # Classic phosphor green
PIP_MID    = rgb565(28, 175, 58)    # Structural borders & labels
PIP_DARK   = rgb565(10, 62, 22)     # Empty segments & subtle lines
PIP_BG     = rgb565(5, 28, 12)      # Subtle CRT active tab tint
PIP_WARN   = rgb565(255, 210, 45)   # Vault-Tec gold/amber highlight
PIP_RAD    = rgb565(255, 78, 52)    # Radiation/critical red-orange

# Minimalist Classic horological palette
CL_WHITE   = rgb565(248, 250, 252)  # Platinum white hero digits
CL_SILVER  = rgb565(175, 184, 198)  # Cool silver secondary text
CL_SLATE   = rgb565(92, 102, 118)   # Muted slate metadata
CL_HAIR    = rgb565(42, 48, 58)     # Whisper hairline dividers
CL_CYAN    = rgb565(56, 210, 230)   # Refined cyan accent
CL_GREEN   = rgb565(52, 220, 128)   # Emerald connected/signal accent
CL_GOLD    = rgb565(240, 192, 72)   # Warm gold sleep/charging accent
CL_RED     = rgb565(245, 76, 76)    # Low-battery/critical red
