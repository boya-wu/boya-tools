import sys
import os
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server


class PlaylistAndChannelTests(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()

    def test_resolve_playlist_entry_url_prefers_webpage_url_over_channel_id(self):
        entry = {
            '_type': 'playlist',
            'id': 'UCIemeN9aVPDXFhbGniiXL2w',
            'title': '區塊勢 - Videos',
            'url': None,
            'webpage_url': 'https://www.youtube.com/channel/UCIemeN9aVPDXFhbGniiXL2w/videos',
        }
        self.assertEqual(
            server.resolve_playlist_entry_url(entry),
            'https://www.youtube.com/channel/UCIemeN9aVPDXFhbGniiXL2w/videos',
        )

    def test_resolve_playlist_entry_url_fallbacks(self):
        self.assertEqual(
            server.resolve_playlist_entry_url({'id': 'UCIemeN9aVPDXFhbGniiXL2w'}),
            'https://www.youtube.com/channel/UCIemeN9aVPDXFhbGniiXL2w/videos',
        )
        self.assertEqual(
            server.resolve_playlist_entry_url({'id': 'PLabcdef123456'}),
            'https://www.youtube.com/playlist?list=PLabcdef123456',
        )

    def test_extract_playlist_items_handles_none_entries(self):
        info = {
            'entries': [
                None,
                {
                    '_type': 'playlist',
                    'id': 'UCIemeN9aVPDXFhbGniiXL2w',
                    'title': '區塊勢 - Videos',
                    'url': None,
                    'webpage_url': 'https://www.youtube.com/channel/UCIemeN9aVPDXFhbGniiXL2w/videos',
                    'playlist_count': 404,
                },
            ]
        }
        items = server.extract_playlist_items(info)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['url'], 'https://www.youtube.com/channel/UCIemeN9aVPDXFhbGniiXL2w/videos')
        self.assertEqual(items[0]['video_count'], 404)

    def test_normalize_youtube_target_url(self):
        self.assertEqual(
            server.normalize_youtube_target_url(
                'https://www.youtube.com/playlist?list=UCIemeN9aVPDXFhbGniiXL2w',
                'playlist',
            ),
            'https://www.youtube.com/channel/UCIemeN9aVPDXFhbGniiXL2w/videos',
        )
        self.assertEqual(
            server.normalize_youtube_target_url(
                'https://www.youtube.com/playlist?list=PL1234567890',
                'playlist',
            ),
            'https://www.youtube.com/playlist?list=PL1234567890',
        )
        self.assertEqual(
            server.normalize_youtube_target_url(
                'https://www.youtube.com/@blocktempo',
                'channel',
            ),
            'https://www.youtube.com/@blocktempo/videos',
        )
        self.assertEqual(
            server.normalize_youtube_target_url(
                'https://www.youtube.com/channel/UCIemeN9aVPDXFhbGniiXL2w/streams',
                'channel',
            ),
            'https://www.youtube.com/channel/UCIemeN9aVPDXFhbGniiXL2w/streams',
        )

    def test_flatten_video_entries_skips_tab_pointers_and_flattens_nested(self):
        entries = [
            {'_type': 'playlist', 'id': 'UC123', 'title': 'Tab without entries'},
            {
                '_type': 'playlist',
                'id': 'UC123',
                'entries': [
                    {'id': 'vid1', 'title': 'Video 1'},
                    None,
                ],
            },
            {'id': 'vid2', 'title': 'Video 2'},
        ]
        flat = server.flatten_video_entries(entries)
        self.assertEqual([e['id'] for e in flat], ['vid1', 'vid2'])

    @patch('server.extract_info_rate_limited')
    def test_api_playlists_endpoint_uses_webpage_url(self, mock_extract):
        mock_extract.side_effect = [
            {'entries': []},
            {
                'entries': [
                    {
                        '_type': 'playlist',
                        'id': 'UCIemeN9aVPDXFhbGniiXL2w',
                        'title': '區塊勢 - Videos',
                        'url': None,
                        'webpage_url': 'https://www.youtube.com/channel/UCIemeN9aVPDXFhbGniiXL2w/videos',
                        'playlist_count': 404,
                    }
                ]
            },
        ]
        resp = self.client.get('/api/playlists?url=https://www.youtube.com/channel/UCIemeN9aVPDXFhbGniiXL2w')
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(
            data['playlists'][0]['url'],
            'https://www.youtube.com/channel/UCIemeN9aVPDXFhbGniiXL2w/videos',
        )

    @patch('server.extract_info_rate_limited')
    def test_api_search_normalizes_uc_playlist_url(self, mock_extract):
        mock_extract.return_value = {
            'title': '區塊勢 - Videos',
            'entries': [{'id': 'abc123', 'title': 'Test Video'}],
        }
        resp = self.client.get(
            '/api/search?type=playlist&url=https://www.youtube.com/playlist?list=UCIemeN9aVPDXFhbGniiXL2w&limit=5'
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['count'], 1)
        called_url = mock_extract.call_args[0][1]
        self.assertEqual(called_url, 'https://www.youtube.com/channel/UCIemeN9aVPDXFhbGniiXL2w/videos')

    @patch('server.extract_info_rate_limited')
    @patch('server.yt_dlp.YoutubeDL')
    def test_enrich_upload_date_ignores_format_errors(self, mock_ydl_cls, mock_extract):
        mock_extract.return_value = {'upload_date': '20261201', 'timestamp': 1796083200}
        upload_date, ts = server.enrich_upload_date('vid123', 'none')
        self.assertEqual(upload_date, '20261201')
        self.assertEqual(ts, 1796083200)
        ydl_opts = mock_ydl_cls.call_args[0][0]
        self.assertTrue(ydl_opts.get('ignore_no_formats_error'))
        self.assertTrue(ydl_opts.get('skip_download'))
        self.assertNotIn('extractor_args', ydl_opts)

    @patch('server.enrich_upload_date')
    def test_api_enrich_dates_endpoint(self, mock_enrich):
        mock_enrich.side_effect = lambda vid, cb: ('20261201', 1796083200) if vid == 'v1' else (None, None)
        resp = self.client.post(
            '/api/enrich-dates',
            json={'video_ids': ['v1', 'v2'], 'cookies_browser': 'none'},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['dates'], {'v1': {'upload_date': '20261201', 'timestamp': 1796083200}})

    def test_get_ydl_opts_does_not_force_web_embedded_client(self):
        opts = server.get_ydl_opts('none')
        self.assertNotIn('extractor_args', opts)

    @patch('yt_downloader.yt_dlp.YoutubeDL')
    def test_extract_youtube_video_info_does_not_force_web_embedded(self, mock_ydl_cls):
        import yt_downloader
        mock_ydl = mock_ydl_cls.return_value.__enter__.return_value
        mock_ydl.extract_info.return_value = {
            'id': '1Ynm3RqYECA',
            'title': 'Test Video',
            'duration': 65,
            'formats': [{'height': 1080, 'vcodec': 'avc1', 'ext': 'mp4', 'fps': 30}],
        }
        info = yt_downloader.extract_youtube_video_info('1Ynm3RqYECA', 'none', server.get_ydl_opts)
        ydl_opts = mock_ydl_cls.call_args[0][0]
        self.assertNotIn('extractor_args', ydl_opts)
        self.assertTrue(ydl_opts.get('noplaylist'))
        self.assertIn('1080', [q['id'] for q in info['qualities']])

    def test_yt_downloader_default_dir_is_user_downloads(self):
        expected = os.path.join(os.path.expanduser('~'), 'Downloads')
        self.assertEqual(server.USER_DOWNLOADS_DIR, expected)


if __name__ == '__main__':
    unittest.main()
