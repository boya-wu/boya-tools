# -*- coding: utf-8 -*-
"""
公開介面與本機真實元件整合測試 (零內部 Mock)

僅測試三個已確認的公開接縫：
1. 字幕解析與格式轉換公開介面 (subtitle_service)
2. 真實 FFmpeg 音訊前處理 (ai_transcriber.prepare_audio_for_ai)
3. Flask 公開 API 端點規格 (/api/media/* 與相容路由)
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import ai_transcriber
import media_downloader
import server
import subtitle_service


class TestSubtitlePublicSeams(unittest.TestCase):
    def test_youtube_json3_converts_to_valid_srt_and_txt(self):
        raw_json3 = json.dumps({
            'events': [
                {'tStartMs': 1000, 'dDurationMs': 2500, 'segs': [{'utf8': 'Hello '}, {'utf8': 'world.'}]},
                {'tStartMs': 4000, 'dDurationMs': 2000, 'segs': [{'utf8': 'Second line.'}]},
            ]
        })
        segments = subtitle_service.parse_subtitle_content(raw_json3, ext='json3')
        srt = subtitle_service.format_segments(segments, fmt='srt')
        txt = subtitle_service.format_segments(segments, fmt='txt')

        self.assertEqual(
            srt,
            "1\n00:00:01,000 --> 00:00:03,500\nHello world.\n\n"
            "2\n00:00:04,000 --> 00:00:06,000\nSecond line.\n",
        )
        self.assertEqual(txt, "Hello world.\n\nSecond line.\n")

    def test_rolling_vtt_deduplicates_repeated_prefix(self):
        raw_vtt = (
            "WEBVTT\n\n"
            "00:00:01.000 --> 00:00:02.000\n今天我們\n\n"
            "00:00:02.000 --> 00:00:03.500\n今天我們 聊聊測試\n"
        )
        segments = subtitle_service.parse_subtitle_content(raw_vtt, ext='vtt')
        self.assertEqual([s['text'] for s in segments], ['今天我們', '聊聊測試'])

    def test_bilibili_json_converts_to_markdown_with_metadata(self):
        raw_bili = json.dumps({
            'body': [
                {'from': 0.5, 'to': 2.5, 'content': '歡迎來到 B 站'},
                {'from': 65.0, 'to': 68.0, 'content': '開始測試'},
            ]
        })
        segments = subtitle_service.parse_subtitle_content(raw_bili, ext='json')
        md = subtitle_service.format_segments(
            segments,
            fmt='md',
            meta={'title': '測試標題', 'platform': 'bilibili', 'lang': 'zh-CN', 'source_label': '內建字幕直抓'},
        )
        self.assertIn('# 測試標題', md)
        self.assertIn('- **平台**: bilibili', md)
        self.assertIn('- `[00:00]` 歡迎來到 B 站', md)
        self.assertIn('- `[01:05]` 開始測試', md)


class TestRealFfmpegAudioPipeline(unittest.TestCase):
    def test_prepare_audio_for_ai_produces_real_optimized_mp3(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src_wav = os.path.join(tmpdir, 'sample.wav')
            gen = subprocess.run(
                [
                    'ffmpeg', '-y', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1.5',
                    '-ar', '44100', '-ac', '2', src_wav,
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(gen.returncode, 0, msg=gen.stderr)

            chunks, work_dir = ai_transcriber.prepare_audio_for_ai(src_wav)
            try:
                self.assertEqual(len(chunks), 1)
                chunk_path, offset = chunks[0]
                self.assertEqual(offset, 0.0)
                self.assertTrue(os.path.exists(chunk_path))
                self.assertGreater(os.path.getsize(chunk_path), 1000)

                probe = subprocess.run(
                    [
                        'ffprobe', '-v', 'error', '-show_entries', 'stream=channels,sample_rate,codec_name',
                        '-of', 'json', chunk_path,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(probe.returncode, 0)
                stream = json.loads(probe.stdout)['streams'][0]
                self.assertEqual(stream['codec_name'], 'mp3')
                self.assertEqual(int(stream['channels']), 1)
                self.assertEqual(int(stream['sample_rate']), 16000)
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)

    def test_prepare_audio_for_ai_splits_long_audio_with_offsets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src_wav = os.path.join(tmpdir, 'long.wav')
            gen = subprocess.run(
                ['ffmpeg', '-y', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=5.0', src_wav],
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(gen.returncode, 0, msg=gen.stderr)

            chunks, work_dir = ai_transcriber.prepare_audio_for_ai(src_wav, chunk_seconds=2)
            try:
                self.assertGreaterEqual(len(chunks), 2)
                self.assertEqual(chunks[0][1], 0.0)
                self.assertGreater(chunks[1][1], 0.0)
                for cpath, _ in chunks:
                    self.assertTrue(os.path.exists(cpath))
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)

    def test_sse_stream_response_emits_keepalive_and_finished(self):
        import time as _time
        with server.app.test_request_context('/'):
            def slow_worker(q):
                _time.sleep(0.16)
                q.put({'status': 'finished', 'percent': 100})

            resp = media_downloader.sse_stream_response(slow_worker, heartbeat_interval=0.05)
            raw_stream = ''.join(resp.response)
            self.assertIn(': keepalive\n\n', raw_stream)
            self.assertIn('"status": "finished"', raw_stream)


class TestPublicFlaskEndpoints(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()

    def test_home_page_exposes_brave_default_and_gemini_controls(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode('utf-8')
        self.assertIn('<option value="brave" selected>', html)
        self.assertIn('yt-dl-google-api-key', html)
        self.assertIn('gemini-3.8-flash', html)

    def test_ai_status_and_config_never_leak_secret(self):
        prev_runtime = ai_transcriber._RUNTIME_KEYS.get('google_gemini')
        prev_env = os.environ.get('GEMINI_API_KEY')
        try:
            r_bad = self.client.post('/api/media/ai-config', json={'google_api_key': '', 'persist_env': False})
            self.assertEqual(r_bad.status_code, 400)

            r_ok = self.client.post(
                '/api/media/ai-config',
                json={'google_api_key': 'AIzaIntegrationCheckKey', 'persist_env': False},
            )
            self.assertEqual(r_ok.status_code, 200)
            data = r_ok.get_json()
            self.assertTrue(data['success'])
            self.assertTrue(data['status']['google_gemini_configured'])
            self.assertEqual(data['status']['default_engine'], 'google_gemini')
            self.assertNotIn('AIzaIntegrationCheckKey', json.dumps(data))

            r_status = self.client.get('/api/media/ai-status')
            self.assertEqual(r_status.status_code, 200)
            self.assertTrue(r_status.get_json()['status']['google_gemini_configured'])
        finally:
            if prev_runtime is None:
                ai_transcriber._RUNTIME_KEYS.pop('google_gemini', None)
            else:
                ai_transcriber._RUNTIME_KEYS['google_gemini'] = prev_runtime
            if prev_env is None:
                os.environ.pop('GEMINI_API_KEY', None)
            else:
                os.environ['GEMINI_API_KEY'] = prev_env

    def test_public_validation_errors_return_400(self):
        self.assertEqual(self.client.post('/api/media/inspect', json={'url': ''}).status_code, 400)
        self.assertEqual(self.client.post('/api/media/batch-inspect', json={'urls': []}).status_code, 400)
        self.assertEqual(self.client.post('/api/media/subtitle', json={'track_url': ''}).status_code, 400)

    def test_platform_and_url_normalization(self):
        self.assertEqual(media_downloader.detect_platform('BV1dK446TESE'), 'bilibili')
        self.assertEqual(
            media_downloader.normalize_media_url('BV1dK446TESE'),
            'https://www.bilibili.com/video/BV1dK446TESE',
        )
        self.assertEqual(media_downloader.detect_platform('aqz-KE-bpKQ'), 'youtube')
        self.assertEqual(
            media_downloader.normalize_media_url('aqz-KE-bpKQ'),
            'https://www.youtube.com/watch?v=aqz-KE-bpKQ',
        )


if __name__ == '__main__':
    unittest.main()
