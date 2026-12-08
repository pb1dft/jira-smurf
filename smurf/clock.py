"""Today's date and the current time, in one place so the demo can fix them."""

from datetime import date, datetime


def current_date():
    """Return today's date. The demo replaces this and current_time to make its chart on a fixed day."""
    return date.today()


def current_time():
    """Return the current local time, as a datetime without a time zone."""
    return datetime.now()
