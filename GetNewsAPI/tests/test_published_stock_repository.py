'''Exercise the read-only published stock history lookup against in-memory SQL.'''

import sqlite3
import unittest
from datetime import datetime
from unittest.mock import Mock

from repositories.publication import PublicationRepository


class PublishedStockRepositoryTests(unittest.TestCase):
    '''Cover eligible rows, chronology, raw metadata and the query bound.'''

    def setUp(self) -> None:
        '''Use SQLite for query semantics and adapt the connector parameter style.'''
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute('''CREATE TABLE rich_crpytonews (
            id INTEGER PRIMARY KEY, published INTEGER, wp_post_id INTEGER, wp_media_id INTEGER,
            wp_post_url TEXT, wp_media_metadata_json TEXT, published_at TEXT,
            wp_post_created_at TEXT, insertDate TEXT
        )''')
        self.conn = Mock()
        self.cursor = self.conn.cursor.return_value

        def execute(statement: str, params: tuple[int | datetime, ...]) -> None:
            '''Evaluate the production SELECT with native bound parameters.'''
            result = self.db.execute(statement.replace('%s', '?'), tuple(
                v.isoformat(' ') if isinstance(v, datetime) else v for v in params
            ))
            self.cursor.fetchall.return_value = [dict(row) for row in result]

        self.cursor.execute.side_effect = execute
        self.connect = Mock(return_value=self.conn)
        self.repo = PublicationRepository(connect=self.connect)

    def test_returns_positive_published_pointers_in_publication_order(self) -> None:
        '''Keep repeated media and raw legacy metadata for the caller to inspect.'''
        self.db.executemany('INSERT INTO rich_crpytonews VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', [
            (1, 1, 11, 45, 'https://site.test/11', 'not json', '2026-12-01', None, None),
            (2, 1, 12, 45, None, None, None, '2026-12-02', None),
            (3, 1, 13, 46, None, '{}', None, None, '2026-12-02'),
            (4, 0, 14, 47, None, '{}', '2026-12-03', None, None),
            (5, 1, 0, 48, None, '{}', '2026-12-03', None, None),
            (6, 1, 16, None, None, '{}', '2026-12-03', None, None),
            (7, 1, None, 49, None, '{}', '2026-12-03', None, None),
            (8, 1, 18, 0, None, '{}', '2026-12-03', None, None),
        ])
        self.db.execute('PRAGMA query_only = ON')
        rows = self.repo.recent_published_stock()
        self.assertEqual([row['wp_post_id'] for row in rows], [13, 12, 11])
        self.assertEqual(rows[-1], {
            'wp_media_id': 45, 'wp_post_id': 11, 'wp_post_url': 'https://site.test/11',
            'wp_media_metadata_json': 'not json', 'stock_used_at': '2026-12-01',
        })
        self.assertIsNone(rows[1]['wp_media_metadata_json'])
        self.conn.cursor.assert_called_once_with(dictionary=True)
        self.cursor.close.assert_called_once_with()
        self.conn.close.assert_called_once_with()

    def test_results_are_capped_in_sql_and_smaller_limits_are_honored(self) -> None:
        '''Return the requested newest subset and cap oversized reads at 400.'''
        self.db.executemany(
            'INSERT INTO rich_crpytonews (id, published, wp_post_id, wp_media_id) VALUES (?, 1, ?, 1)',
            ((index, index) for index in range(1, 411)),
        )
        self.assertEqual(len(self.repo.recent_published_stock(limit=9000)), 400)
        self.assertEqual(self.cursor.execute.call_args.args[1], (400,))
        self.assertEqual([row['wp_post_id'] for row in self.repo.recent_published_stock(limit=2)], [410, 409])

    def test_empty_and_invalid_limits_do_not_open_a_connection(self) -> None:
        '''Reject invalid input and return empty requests without opening a database.'''
        self.assertEqual(self.repo.recent_published_stock(limit=0), [])
        self.assertEqual(self.repo.recent_published_stock(limit=-1), [])
        with self.assertRaises(ValueError):
            self.repo.recent_published_stock(limit=True)
        self.connect.assert_not_called()

    def test_cooldown_does_not_consume_the_page_of_reusable_stock(self) -> None:
        '''Include recent uses and the bounded old page even with more than 400 recent posts.'''
        self.db.executemany(
            'INSERT INTO rich_crpytonews (id, published, wp_post_id, wp_media_id, published_at) '
            'VALUES (?, 1, ?, 1, ?)',
            ((i, i, '2026-12-18' if i > 3 else '2026-11-30') for i in range(1, 405)),
        )
        since = datetime(2026, 12, 1)
        rows = self.repo.recent_published_stock(limit=1, recent_since=since)
        self.assertEqual(len(rows), 402)
        self.assertEqual(rows[-1]['wp_post_id'], 3)
        self.db.executemany(
            'INSERT INTO rich_crpytonews (id, published, wp_post_id, wp_media_id) VALUES (?, 1, ?, 1)',
            ((i, i) for i in range(405, 1005)),
        )
        rows = self.repo.recent_published_stock(limit=1, recent_since=since)
        self.assertEqual(len(rows), 1002)
        self.assertEqual(rows[-1]['wp_post_id'], 3)
        self.assertIn(1004, {row['wp_post_id'] for row in rows[:-1]})
