# -*- coding: utf-8 -*-
r"""
真實外部平台整合冒煙測試 (Live Smoke Tests)

專門抓真實外部地雷：YouTube 字幕抓取、Bilibili CDN 403/567、
Brave Cookie 鎖定自動降級、Google Gemini API 實機連通性。

執行方式：
    $env:RUN_LIVE_SMOKE="1"; .\venv\Scripts\python.exe -m unittest tests/test_live_smoke.py -v
r"""
import os
import tempfile
import unittest

import ai_transcriber
import server

RUN_LIVE = os.environ.get('RUN_LIVE_SMOKE', '').strip() == '1'


@unittest.skipUnless(RUN_LIVE, "僅在設定 RUN_LIVE_SMOKE=1 時執行真實網路冒煙測試")
class TestLivePlatformSmoke(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()

    def test_youtube_inspect_and_subtitle_download_via_api(self):
        url = 'https://www.youtube.com/watch?v=jNQXAC9IVRw'
        r_info = self.client.post('/api/media/inspect', json={'url': url, 'cookies_browser': 'brave'})
        self.assertEqual(r_info.status_code, 200, msg=r_info.get_data(as_text=True))
        info = r_info.get_json()['info']
        self.assertEqual(info['platform'], 'youtube')
        tracks = info['subtitles']['tracks']
        self.assertGreater(len(tracks), 0, "預期 YouTube 測試影片至少應有一條字幕軌")

        with tempfile.TemporaryDirectory() as tmpdir:
            r_sub = self.client.post('/api/media/subtitle', json={
                'track_url': tracks[0]['url'],
                'ext': tracks[0]['ext'],
                'platform': 'youtube',
                'format': 'srt',
                'title': info['title'],
                'lang': tracks[0]['lang'],
                'output_dir': tmpdir,
                'save_file': True,
            })
            self.assertEqual(r_sub.status_code, 200, msg=r_sub.get_data(as_text=True))
            sub_data = r_sub.get_json()
            self.assertTrue(sub_data['success'])
            self.assertIn('-->', sub_data['content'])
            self.assertTrue(os.path.exists(sub_data['path']))

    def test_bilibili_download_mp3_with_brave_default_via_api(self):
        url = 'https://www.bilibili.com/video/BV1dK446TESE/'
        with tempfile.TemporaryDirectory() as tmpdir:
            r_dl = self.client.post('/api/media/download', json={
                'url': url,
                'quality': 'audio_mp3',
                'output_dir': tmpdir,
                'cookies_browser': 'brave',
            })
            self.assertEqual(r_dl.status_code, 200, msg=r_dl.get_data(as_text=True))
            dl_data = r_dl.get_json()
            self.assertTrue(dl_data['success'])
            self.assertTrue(dl_data['filename'].endswith('.mp3'))
            self.assertTrue(os.path.exists(dl_data['path']))
            self.assertGreater(dl_data['size'], 100_000)

    def test_live_google_gemini_if_key_configured(self):
        if not ai_transcriber.get_google_api_key():
            self.skipTest("尚未設定 GEMINI_API_KEY / GOOGLE_API_KEY，略過 Gemini 實機呼叫")

        import subprocess
        with tempfile.TemporaryDirectory() as tmpdir:
            wav_path = os.path.join(tmpdir, 'ping.wav')
            subprocess.run(
                ['ffmpeg', '-y', '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono', '-t', '1.0', wav_path],
                check=True,
                capture_output=True,
            )
            segs, engine_used = ai_transcriber.transcribe_audio(wav_path, engine='google_gemini')
            self.assertEqual(engine_used, 'google_gemini')
            self.assertIsInstance(segs, list)


if __name__ == '__main__':
    unittest.main()
