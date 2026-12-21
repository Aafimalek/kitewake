"""Timing shared by the kite and the drawings: easing curves, and whether Windows asks for less motion."""

import ctypes
import math

SPI_GETCLIENTAREAANIMATION = 0x1042


def reduced():
    """True when Windows' Animation effects are off (Settings > Accessibility > Visual effects)."""
    on = ctypes.c_int(1)
    if not ctypes.windll.user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(on), 0):
        return False
    return not on.value


def clamp(u):
    return min(1.0, max(0.0, u))


def smoothstep(u):
    """Slow, fast, slow: 3u² - 2u³."""
    u = clamp(u)
    return u * u * (3 - 2 * u)


def ease_out(u):
    """Fast, then slowing to a stop (cubic)."""
    return 1 - (1 - clamp(u)) ** 3


POP_SETTLED = 0.9  # seconds after which pop() is exactly 1


def pop(t, start=0.5, response=0.4, damping=0.6):
    """The scale of something springing up from `start` t seconds ago, as SwiftUI's spring(response:, dampingFraction:).

    It overshoots a little, then settles at exactly 1."""
    if t >= POP_SETTLED:
        return 1.0
    if t <= 0:
        return start
    omega = 2 * math.pi / response
    decay = damping * omega
    ring = omega * math.sqrt(1 - damping**2)
    return 1 - (1 - start) * math.exp(-decay * t) * (math.cos(ring * t) + decay / ring * math.sin(ring * t))
