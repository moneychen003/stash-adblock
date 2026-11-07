"""Release gate checks: safe changes can advance; broader input cannot."""
from datetime import datetime, timezone
import unittest

from sync_upstream import ReviewRequired, awa_rules, checked_diff, digest, fmz_plan, next_version


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.fmz = [f'host, ads{i}.example.org, reject' for i in range(15)]
        self.awa = [f'DOMAIN,ads{i}.example.org' for i in range(15)]

    def test_awa_allows_a_small_exact_domain_update(self):
        new = self.awa[:-1] + ['DOMAIN,new-ads.example.org']
        _, added, removed = checked_diff(self.awa, new, 'awa', [])
        self.assertEqual((added, removed), (1, 1))

    def test_awa_holds_broad_or_excessive_changes(self):
        for change in (['DOMAIN-SUFFIX,example.org'], ['DOMAIN,new-ads.api.example.org']):
            with self.assertRaises(ReviewRequired):
                checked_diff(self.awa, self.awa + change, 'awa', ['*.api.example.org'])
        with self.assertRaises(ReviewRequired):
            checked_diff(self.awa, self.awa[:5], 'awa', [])
        with self.assertRaises(ReviewRequired):
            awa_rules(b'payload: [123, []]\n')

    def test_fmz_keeps_manual_exclusions_when_line_numbers_shift(self):
        before = ('\n'.join(self.fmz) + '\n').encode()
        after = b'# New comment\nhost, new-ads.example.org, reject\n' + before
        policy = {'excluded': [{'line': 4, 'source': self.fmz[3], 'reason': 'existing review'}]}
        added, removed, policies = fmz_plan(before, after, [policy], [])
        self.assertEqual((added, removed), (1, 0))
        self.assertEqual(policies[0]['excluded'], [{'line': 6, 'source': self.fmz[3], 'reason': 'existing review'}])
        self.assertEqual(policies[0]['source_sha256'], digest(after))

    def test_fmz_holds_rewrites_mitm_and_removal_of_reviewed_rows(self):
        before = ('\n'.join(self.fmz) + '\n').encode()
        policy = {'excluded': [{'line': 1, 'source': self.fmz[0], 'reason': 'existing review'}]}
        for after in (before + b'^https://a.example.org/ url script-response-body https://b.example.org/x.js\n',
                      before + b'hostname = *.example.org\n', before.split(b'\n', 1)[1]):
            with self.assertRaises(ReviewRequired):
                fmz_plan(before, after, [policy], [])

    def test_version_advances_on_the_china_release_date(self):
        now = datetime(2026, 11, 4, 16, tzinfo=timezone.utc)
        self.assertEqual(next_version('2026.11.04.4', now), '2026.11.05.1')
        self.assertEqual(next_version('2026.11.05.1', now), '2026.11.05.2')


if __name__ == '__main__':
    unittest.main()
