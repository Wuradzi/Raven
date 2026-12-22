"""Порожня відповідь пошукових рушіїв повторюється; інші збої — ні."""
import unittest
from unittest.mock import patch

from services.web.search import SearchError, WebSearchService, search_failure_reason

ROWS = [{"title": "t", "body": "b", "href": "https://example.com"}]
EMPTY = RuntimeError("No results found.")


class SearchRetryTests(unittest.TestCase):
    def run_search(self, effects, clock=None):
        with patch.object(WebSearchService, "_search", side_effect=effects) as search, \
                patch("services.web.search.time") as fake:
            fake.monotonic.side_effect = clock or (lambda: 0.0)
            try:
                return WebSearchService._search_retrying("запит", 5), search.call_count
            except Exception as exc:
                return search_failure_reason(exc), search.call_count

    def test_success_is_not_repeated(self):
        self.assertEqual(self.run_search([ROWS]), (ROWS, 1))

    def test_empty_answer_is_repeated_until_rows(self):
        self.assertEqual(self.run_search([EMPTY, [], ROWS]), (ROWS, 3))

    def test_attempts_are_bounded_and_reason_is_kept(self):
        self.assertEqual(self.run_search([EMPTY] * 5), ("no_results", 3))
        self.assertEqual(self.run_search([[]] * 5), ("no_results", 3))

    def test_other_failures_are_reported_at_once(self):
        for error, reason in ((TimeoutError(), "timeout"), (SearchError("tls_error"), "tls_error")):
            self.assertEqual(self.run_search([error, ROWS]), (reason, 1))

    def test_no_late_attempt_near_the_overall_timeout(self):
        times = iter((0.0, 7.0))
        self.assertEqual(self.run_search([EMPTY, ROWS], lambda: next(times)), ("no_results", 1))


if __name__ == "__main__":
    unittest.main()
