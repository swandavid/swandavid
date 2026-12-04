import datetime
import os
import unittest

import profile_facts

BIRTHDAY = datetime.date(2000, 12, 21)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class UptimeTests(unittest.TestCase):
    def test_compact_form(self):
        self.assertEqual(profile_facts.uptime(BIRTHDAY, datetime.date(2026, 12, 4)), '25y 11m 13d')

    def test_birthday_gets_a_cake(self):
        self.assertEqual(profile_facts.uptime(BIRTHDAY, datetime.date(2026, 12, 21)), '26y 0m 0d 🎂')

    def test_month_anniversary_is_not_a_birthday(self):
        self.assertEqual(profile_facts.uptime(BIRTHDAY, datetime.date(2027, 1, 21)), '26y 1m 0d')

    def test_singular_units(self):
        self.assertEqual(profile_facts.uptime(BIRTHDAY, datetime.date(2002, 1, 22)), '1y 1m 1d')


class LoadTests(unittest.TestCase):
    def test_real_profile_has_uptime_first_then_rows_in_file_order(self):
        facts = profile_facts.load(os.path.join(ROOT, 'profile.toml'), datetime.date(2026, 12, 4))
        self.assertEqual(facts['name'], 'David Swan')
        keys = [key for key, _ in facts['info']]
        self.assertEqual(keys, ['uptime', 'focus', 'stack', 'editor', 'speaks', 'email', 'linkedin', 'discord'])
        self.assertEqual(facts['info'][0], ('uptime', '25y 11m 13d'))


if __name__ == '__main__':
    unittest.main()
