#!/usr/bin/env python3
"""
jalali_utils.py - Persian (Solar Hijri / Jalali) Calendar Conversion & Utilities

Provides bi-directional Gregorian <-> Jalali date conversion, localized Persian digits,
day-of-week indices matching Iranian university schedules (0=Saturday ... 6=Friday),
and Shamsi month names. Supports jdatetime with a zero-dependency pure Python fallback.
"""

import datetime
from typing import Optional, Tuple

try:
    import jdatetime
    HAS_JDATETIME = True
except ImportError:
    HAS_JDATETIME = False

PERSIAN_MONTH_NAMES = [
    "فروردین", "اردیبهشت", "خرداد",
    "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر",
    "دی", "بهمن", "اسفند"
]

PERSIAN_DAY_NAMES = [
    "شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه"
]

PERSIAN_DIGITS_MAP = {
    '0': '۰', '1': '۱', '2': '۲', '3': '۳', '4': '۴',
    '5': '۵', '6': '۶', '7': '۷', '8': '۸', '9': '۹'
}


def to_persian_digits(text: str) -> str:
    """Converts standard Latin ASCII digits (0-9) to Persian Eastern Arabic digits (۰-۹)."""
    return "".join(PERSIAN_DIGITS_MAP.get(ch, ch) for ch in str(text))


def to_latin_digits(text: str) -> str:
    """Converts Persian Eastern Arabic digits to standard Latin ASCII digits."""
    reverse_map = {v: k for k, v in PERSIAN_DIGITS_MAP.items()}
    return "".join(reverse_map.get(ch, ch) for ch in str(text))


# Pure Python Astronomical Calendar Conversion (Fallback if jdatetime missing)
def _gregorian_to_jalali_pure(gy: int, gm: int, gd: int) -> Tuple[int, int, int]:
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy - 1600 if gm > 2 else gy - 1601
    days = 365 * gy2 + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 - 80 + gd + g_d_m[gm - 1]
    jy = 979 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + days // 31
        jd = 1 + days % 31
    else:
        jm = 7 + (days - 186) // 30
        jd = 1 + (days - 186) % 30
    return jy, jm, jd


def _jalali_to_gregorian_pure(jy: int, jm: int, jd: int) -> Tuple[int, int, int]:
    jy2 = jy + 1595
    days = -355668 + 365 * jy2 + (jy2 // 33) * 8 + ((jy2 % 33) + 3) // 4 + jd
    if jm < 7:
        days += (jm - 1) * 31
    else:
        days += (jm - 7) * 30 + 186
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd_m = [0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    if (gy % 4 == 0 and gy % 100 != 0) or (gy % 400 == 0):
        gd_m[2] = 29
    gm = 0
    while gm < 12 and days >= gd_m[gm + 1]:
        gm += 1
        days -= gd_m[gm]
    return gy, gm + 1, days + 1


def gregorian_to_jalali(year: int, month: int, day: int) -> Tuple[int, int, int]:
    """Converts a Gregorian date (year, month, day) to Jalali (jy, jm, jd)."""
    if HAS_JDATETIME:
        j_date = jdatetime.date.fromgregorian(year=year, month=month, day=day)
        return j_date.year, j_date.month, j_date.day
    return _gregorian_to_jalali_pure(year, month, day)


def jalali_to_gregorian(jy: int, jm: int, jd: int) -> Tuple[int, int, int]:
    """Converts a Jalali date (jy, jm, jd) to Gregorian (year, month, day)."""
    if HAS_JDATETIME:
        g_date = jdatetime.date(jy, jm, jd).togregorian()
        return g_date.year, g_date.month, g_date.day
    return _jalali_to_gregorian_pure(jy, jm, jd)


def get_jalali_day_of_week(jy: int, jm: int, jd: int) -> int:
    """
    Returns the Jalali day-of-week index:
    0: شنبه (Saturday)
    1: یکشنبه (Sunday)
    2: دوشنبه (Monday)
    3: سه‌شنبه (Tuesday)
    4: چهارشنبه (Wednesday)
    5: پنج‌شنبه (Thursday)
    6: جمعه (Friday)
    """
    gy, gm, gd = jalali_to_gregorian(jy, jm, jd)
    dt = datetime.date(gy, gm, gd)
    # Python weekday(): Monday=0, Tuesday=1, Wednesday=2, Thursday=3, Friday=4, Saturday=5, Sunday=6
    # We map Saturday to 0:
    return (dt.weekday() + 2) % 7


def get_persian_day_name(day_index: int) -> str:
    """Returns the Persian name of the day (0=شنبه, 1=یکشنبه ...)."""
    return PERSIAN_DAY_NAMES[day_index % 7]


def get_current_jalali_date() -> Tuple[int, int, int]:
    """Returns today's date in Jalali (year, month, day)."""
    today = datetime.date.today()
    return gregorian_to_jalali(today.year, today.month, today.day)


def format_jalali_date(jy: int, jm: int, jd: int, localized_digits: bool = False) -> str:
    """Formats Jalali date as YYYY-MM-DD or localized فارسی YYYY/MM/DD."""
    raw = f"{jy:04d}-{jm:02d}-{jd:02d}"
    if localized_digits:
        return to_persian_digits(f"{jy:04d}/{jm:02d}/{jd:02d}")
    return raw


def parse_jalali_string(date_str: str) -> Tuple[int, int, int]:
    """Parses 'YYYY-MM-DD' or 'YYYY/MM/DD' into (year, month, day)."""
    clean = to_latin_digits(date_str.strip()).replace("/", "-")
    parts = clean.split("-")
    if len(parts) == 3:
        return int(parts[0]), int(parts[1]), int(parts[2])
    raise ValueError(f"Invalid Jalali date format: '{date_str}'")


if __name__ == "__main__":
    jy, jm, jd = get_current_jalali_date()
    day_idx = get_jalali_day_of_week(jy, jm, jd)
    print(f"Today: {format_jalali_date(jy, jm, jd)} ({get_persian_day_name(day_idx)})")
    print(f"Persian Formatted: {format_jalali_date(jy, jm, jd, localized_digits=True)}")

