"""
The hand-written facts on the profile card (name, role, contact rows...),
read from profile.toml so changing them never means editing the collector.
"""
import tomllib
from dateutil import relativedelta


def load(path, today):
    """
    Returns the card's identity fields plus its `info` rows, with the computed
    'uptime' row first.
    """
    with open(path, 'rb') as f:
        facts = tomllib.load(f)
    return {
        'name': facts['name'],
        'role': facts['role'],
        'company': facts['company'],
        'info': [('uptime', uptime(facts['birthday'], today))] + list(facts['info'].items()),
    }


def uptime(birthday, today):
    """
    Time since `birthday` in the card's compact form, e.g. '25y 11m 13d',
    with a cake on the birthday itself.
    """
    diff = relativedelta.relativedelta(today, birthday)
    cake = ' 🎂' if diff.months == 0 and diff.days == 0 else ''
    return f'{diff.years}y {diff.months}m {diff.days}d{cake}'
