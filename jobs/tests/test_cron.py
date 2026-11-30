from datetime import datetime, timezone

from django.test import SimpleTestCase

from jobs import cron, status_codes


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


class CronParseTests(SimpleTestCase):
    def test_aliases_expand(self):
        self.assertEqual(cron.parse("@daily"), cron.CronFields("0", "0", "*", "*", "*"))
        self.assertEqual(cron.parse("@HOURLY").minute, "0")

    def test_invalid_expressions_rejected(self):
        for expr in ["", "* * * *", "61 * * * *", "* 25 * * *", "@every5m", "a b c d e", "* * * * * *"]:
            with self.subTest(expr=expr), self.assertRaises(cron.CronError):
                cron.parse(expr)

    def test_unknown_timezone_rejected(self):
        with self.assertRaises(cron.CronError):
            cron.validate("* * * * *", "Mars/Olympus")

    def test_never_firing_expression_rejected(self):
        with self.assertRaises(cron.CronError):
            cron.validate("0 0 30 2 *")


class NextRunTests(SimpleTestCase):
    def test_step_minutes(self):
        runs = cron.next_runs("*/15 * * * *", after=utc(2026, 1, 1, 10, 7), count=3)
        self.assertEqual(runs, [utc(2026, 1, 1, 10, 15), utc(2026, 1, 1, 10, 30), utc(2026, 1, 1, 10, 45)])

    def test_strictly_after(self):
        self.assertEqual(cron.next_runs("0 * * * *", after=utc(2026, 1, 1, 10, 0))[0], utc(2026, 1, 1, 11, 0))

    def test_timezone_is_respected(self):
        # 09:00 in Kolkata (UTC+5:30) is 03:30 UTC
        run = cron.next_runs("0 9 * * *", "Asia/Kolkata", after=utc(2026, 1, 1, 12, 0))[0]
        self.assertEqual(run, utc(2026, 1, 2, 3, 30))

    def test_day_of_week_sunday_is_zero(self):
        # 2026-01-01 is a Thursday; next Monday is 2026-01-05
        self.assertEqual(cron.next_runs("30 8 * * 1", after=utc(2026, 1, 1))[0], utc(2026, 1, 5, 8, 30))
        self.assertEqual(cron.next_runs("0 0 * * 0", after=utc(2026, 1, 1))[0], utc(2026, 1, 4, 0, 0))

    def test_leap_day(self):
        self.assertEqual(cron.next_runs("0 12 29 2 *", after=utc(2026, 3, 1))[0], utc(2028, 2, 29, 12, 0))


class StatusCodeSpecTests(SimpleTestCase):
    def test_matching(self):
        self.assertTrue(status_codes.matches("2xx", 204))
        self.assertFalse(status_codes.matches("2xx", 301))
        self.assertTrue(status_codes.matches("200,3xx", 302))
        self.assertTrue(status_codes.matches("200-204", 202))
        self.assertFalse(status_codes.matches("200-204", 205))

    def test_invalid_specs(self):
        for spec in ["", "abc", "6xx", "99", "300-200"]:
            with self.subTest(spec=spec), self.assertRaises(status_codes.StatusSpecError):
                status_codes.parse_spec(spec)
