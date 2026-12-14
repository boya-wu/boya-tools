# -*- coding: utf-8 -*-
"""
統一媒體解析、下載與智慧逐字稿核心模組 (支援 YouTube / Bilibili / 通用網站)

整合原本分散在 server.py 與 yt_downloader.py 的重複邏輯：
- 統一 SSE 串流工廠 (`sse_stream_response`)
- 統一平台偵測與網址標準化 (`detect_platform`, `normalize_media_url`)
- 單次解析同時取得影片資訊、可用畫質與全字幕軌道 (含 10 分鐘記憶體快取)
- 多網址並行批量解析 (`ThreadPoolExecutor`)
- 智慧逐字稿流程：優先毫秒級直抓字幕；無字幕時自動下載 MP3 並由 AI 轉錄
"""
import os
import re
import json
import time
import queue
import threading
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import request, jsonify, Response, stream_with_context
import yt_dlp

import subtitle_service
import ai_transcriber

logger = logging.getLogger(__name__)

# 記憶體解析快取：避免剛偵測完點選下載字幕/畫質又要重跑 yt-dlp
_INFO_CACHE = {}
_INFO_CACHE_LOCK = threading.Lock()
_INFO_CACHE_TTL = 600  # 10 分鐘
_INFO_CACHE_MAX = 120


_ANSI_ESCAPE_RE = re.compile(r'\x1b\[[0-9;]*m')


def _clean_error_message(msg):
    return _ANSI_ESCAPE_RE.sub('', str(msg or '')).strip()


def _is_cookie_db_error(err):
    s = str(err or '').lower()
    return (
        'cookie database' in s
        or 'could not copy' in s
        or 'dpapi' in s
        or 'app-bound' in s
        or 'failed to decrypt' in s
    )


def _is_http_cdn_retryable(err):
    s = str(err or '').lower()
    return (
        'http error 403' in s
        or 'http error 567' in s
        or 'http error 412' in s
        or 'unable to download video data' in s
    )


def _run_with_cookie_fallback(cookies_browser, run_fn, progress_queue=None):
    """
    執行 yt-dlp 任務；若 Windows 上開啟中的瀏覽器 (如 Brave/Chrome) 鎖定 Cookie 資料庫，
    依序自動降級嘗試專案目錄 cookies.txt 或免 Cookie ('none') 模式繼續完成任務。
    """
    chosen = (cookies_browser or 'brave').strip()
    try:
        return run_fn(chosen)
    except Exception as e:
        if not _is_cookie_db_error(e) or chosen == 'none':
            raise

        fallbacks = []
        cookies_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cookies.txt')
        if chosen != 'cookies.txt' and os.path.exists(cookies_file):
            fallbacks.append('cookies.txt')
        fallbacks.append('none')

        last_err = e
        for fb in fallbacks:
            msg = (
                f"⚠️ {chosen} 瀏覽器執行中鎖定 Cookie 資料庫，已自動切換為 "
                f"{'cookies.txt' if fb == 'cookies.txt' else '免 Cookie 模式'} 繼續執行..."
            )
            logger.warning(f"{msg} (原始錯誤: {_clean_error_message(e)})")
            if progress_queue:
                progress_queue.put({'status': 'processing', 'percent': 5, 'message': msg})
            try:
                return run_fn(fb)
            except Exception as fb_err:
                last_err = fb_err
                if not _is_cookie_db_error(fb_err):
                    raise
        raise last_err


def sse_stream_response(worker_fn, heartbeat_interval=5.0):
    """
    統一的 SSE (Server-Sent Events) 串流工廠。
    worker_fn 接收一個 progress_queue，負責放入進度字典並在結束時處理例外。
    內建定期 heartbeat (`: keepalive`) 防止長耗時 AI 推論期間瀏覽器/連線閒置斷開。
    """
    def generate():
        progress_queue = queue.Queue()

        def _runner():
            try:
                worker_fn(progress_queue)
            except Exception as e:
                clean_msg = _clean_error_message(e)
                logger.error(f"SSE worker error: {clean_msg}")
                progress_queue.put({'status': 'error', 'message': clean_msg})
            finally:
                progress_queue.put(None)

        threading.Thread(target=_runner, daemon=True).start()

        while True:
            try:
                msg = progress_queue.get(timeout=heartbeat_interval)
            except queue.Empty:
                yield ": keepalive\n\n"
                continue
            if msg is None:
                break
            yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"

    return Response(stream_with_context(generate()), mimetype='text/event-stream')


def sse_error_response(message):
    err_msg = json.dumps({'status': 'error', 'message': message}, ensure_ascii=False)
    return Response(f"data: {err_msg}\n\n", mimetype='text/event-stream')


def detect_platform(url_or_id):
    s = (url_or_id or '').strip().lower()
    if not s:
        return 'other'
    if 'bilibili.com' in s or 'b23.tv' in s or re.fullmatch(r'bv[0-9a-z]{8,}', s) or re.fullmatch(r'av\d+', s):
        return 'bilibili'
    if 'youtube.com' in s or 'youtu.be' in s or 'youtube-nocookie.com' in s:
        return 'youtube'
    if 'twitter.com' in s or 'x.com' in s:
        return 'twitter'
    if not s.startswith('http://') and not s.startswith('https://'):
        if re.fullmatch(r'[0-9A-Za-z_-]{11}', (url_or_id or '').strip()):
            return 'youtube'
    return 'other'


def normalize_media_url(url_or_id):
    clean = (url_or_id or '').strip()
    if not clean:
        raise ValueError("請輸入影片網址或影片 ID")
    if clean.startswith('http://') or clean.startswith('https://'):
        return clean
    if re.fullmatch(r'[Bb][Vv][0-9A-Za-z]{8,}', clean):
        return f"https://www.bilibili.com/video/{clean}"
    if re.fullmatch(r'[Aa][Vv]\d+', clean):
        return f"https://www.bilibili.com/video/{clean.lower()}"
    return f"https://www.youtube.com/watch?v={clean}"


def _build_ydl_opts(cookies_browser='brave', extra_opts=None, get_ydl_opts_func=None, platform='youtube'):
    base_extra = {
        'retries': 5,
        'fragment_retries': 5,
        'extractor_retries': 3,
    }
    if platform == 'bilibili':
        # Bilibili CDN 強制要求 M4S 串流帶 Range header，否則會回傳 403 / 567
        base_extra['http_chunk_size'] = 4 * 1024 * 1024
    if extra_opts:
        base_extra.update(extra_opts)

    if get_ydl_opts_func:
        return get_ydl_opts_func(cookies_browser, base_extra)

    opts = {
        'quiet': True,
        'no_warnings': True,
        'logger': logger,
        'remote_components': ['ejs:github'],
        'js_runtimes': {'node': {}},
    }
    if cookies_browser and cookies_browser != 'none':
        if cookies_browser == 'cookies.txt':
            cookies_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cookies.txt')
            if os.path.exists(cookies_file):
                opts['cookiefile'] = cookies_file
        else:
            opts['cookiesfrombrowser'] = (cookies_browser,)
    opts.update(base_extra)
    return opts


def _format_duration(duration):
    duration = int(duration or 0)
    if duration <= 0:
        return '--:--'
    mins, secs = divmod(duration, 60)
    hours, mins = divmod(mins, 60)
    return f"{hours:02d}:{mins:02d}:{secs:02d}" if hours > 0 else f"{mins:02d}:{secs:02d}"


def _build_qualities_list(info):
    formats = info.get('formats') or []
    video_resolutions = {}

    for f in formats:
        h = f.get('height')
        if not h:
            continue
        vcodec = f.get('vcodec') or ''
        if vcodec == 'none':
            continue

        fps = f.get('fps') or 30
        ext = f.get('ext') or 'mp4'
        filesize = f.get('filesize') or f.get('filesize_approx') or 0
        resolution = f.get('resolution') or f"{f.get('width', '')}x{h}"

        prev = video_resolutions.get(h)
        if not prev or fps > prev.get('fps', 0) or (filesize and filesize > prev.get('filesize', 0)):
            video_resolutions[h] = {
                'height': h,
                'fps': fps,
                'resolution': resolution,
                'ext': ext,
                'filesize': filesize,
            }

    sorted_heights = sorted(video_resolutions.keys(), reverse=True)
    qualities = [
        {
            'id': 'best',
            'label': '⭐ 最佳畫質 (自動最高 + 音訊, MP4)',
            'height': 99999,
            'note': '自動挑選該影片最高解析度並合併最佳音訊',
        }
    ]
    standard_labels = {
        4320: '8K Ultra HD',
        2160: '4K Ultra HD',
        1440: '2K Quad HD',
        1080: '1080p Full HD',
        720: '720p HD',
        480: '480p SD',
        360: '360p 流暢',
        240: '240p 低畫質',
        144: '144p 極低畫質',
    }
    for h in sorted_heights:
        v_item = video_resolutions[h]
        fps_str = f" {int(v_item['fps'])}fps" if v_item['fps'] and v_item['fps'] > 30 else ""
        name_prefix = standard_labels.get(h, f"{h}p")
        label = f"{name_prefix}{fps_str} ({v_item['resolution']}, MP4)"
        size_note = f" (約 {round(v_item['filesize'] / (1024 * 1024), 1)} MB)" if v_item['filesize'] else ""
        qualities.append({
            'id': str(h),
            'label': label,
            'height': h,
            'fps': v_item['fps'],
            'note': f"解析度: {v_item['resolution']}{size_note}",
        })

    qualities.append({
        'id': 'audio_mp3',
        'label': '🎵 純音訊 (MP3 192kbps)',
        'height': 0,
        'note': '擷取音訊並自動轉檔為 MP3',
    })
    qualities.append({
        'id': 'audio_m4a',
        'label': '🎵 純音訊 (M4A 原生格式)',
        'height': 0,
        'note': '無損快速擷取原始 AAC/M4A 音訊',
    })
    return qualities


def extract_media_info(url_or_id, cookies_browser='brave', get_ydl_opts_func=None, use_cache=True):
    """
    單次解析影片完整資訊：平台、基本中繼資料、可用畫質、全部字幕軌道。
    """
    clean_url = normalize_media_url(url_or_id)
    platform = detect_platform(clean_url)
    cache_key = (clean_url, cookies_browser or 'brave')

    if use_cache:
        with _INFO_CACHE_LOCK:
            cached = _INFO_CACHE.get(cache_key)
            if cached and (time.time() - cached['ts']) < _INFO_CACHE_TTL:
                return cached['data']

    def _run_extract(effective_cookie):
        opts = _build_ydl_opts(
            cookies_browser=effective_cookie,
            extra_opts={
                'skip_download': True,
                'quiet': True,
                'no_warnings': True,
                'noplaylist': True,
                'ignore_no_formats_error': True,
            },
            get_ydl_opts_func=get_ydl_opts_func,
            platform=platform,
        )
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(clean_url, download=False)

    info = _run_with_cookie_fallback(cookies_browser, _run_extract)

    # 若為播放清單或合輯首頁，取第一個項目或維持主體
    if info and info.get('_type') == 'playlist' and info.get('entries'):
        first = next((e for e in info['entries'] if e), None)
        if first:
            info = first

    thumbnails = info.get('thumbnails') or []
    thumbnail_url = info.get('thumbnail') or (thumbnails[-1].get('url') if thumbnails else '')
    duration = info.get('duration') or 0

    tracks = subtitle_service.extract_subtitle_tracks(info, platform=platform)

    result = {
        'id': info.get('id'),
        'platform': platform,
        'title': info.get('title') or info.get('id') or '未命名影片',
        'uploader': info.get('uploader') or info.get('channel') or '',
        'duration': duration,
        'duration_str': _format_duration(duration),
        'thumbnail': thumbnail_url,
        'webpage_url': info.get('webpage_url') or clean_url,
        'qualities': _build_qualities_list(info),
        'subtitles': {
            'has_subtitles': len(tracks) > 0,
            'count': len(tracks),
            'tracks': tracks,
        },
    }

    with _INFO_CACHE_LOCK:
        if len(_INFO_CACHE) >= _INFO_CACHE_MAX:
            oldest_key = min(_INFO_CACHE.keys(), key=lambda k: _INFO_CACHE[k]['ts'])
            _INFO_CACHE.pop(oldest_key, None)
        _INFO_CACHE[cache_key] = {'ts': time.time(), 'data': result}

    return result


def download_media(
    url_or_id,
    quality='best',
    output_dir='',
    cookies_browser='brave',
    progress_queue=None,
    get_ydl_opts_func=None,
    default_downloads_dir='',
    filename_override=None,
    skip_if_exists=False,
):
    """
    統一影音與音訊下載器 (支援 YouTube, Bilibili 等 yt-dlp 支援網站)。
    quality 支援: 'best', 高度字串 ('1080','720'...), 'audio_mp3', 'audio_m4a', 'audio_raw'
    回傳：(final_path, filename, file_size)
    """
    clean_url = normalize_media_url(url_or_id)
    platform = detect_platform(clean_url)
    target_dir = output_dir if output_dir else default_downloads_dir
    os.makedirs(target_dir, exist_ok=True)

    # 若指定完整檔名 (e.g. batch 舊流程無字幕音訊下載)，先檢查快取
    if skip_if_exists and filename_override:
        base_name = subtitle_service.sanitize_filename_part(filename_override)
        check_exts = ('mp3',) if quality == 'audio_mp3' else ('m4a', 'webm', 'opus', 'ogg', 'mp4', 'mp3')
        for ext in check_exts:
            candidate = os.path.join(target_dir, f"{base_name}.{ext}")
            if os.path.exists(candidate):
                return candidate, os.path.basename(candidate), os.path.getsize(candidate)

    if progress_queue:
        progress_queue.put({'status': 'processing', 'percent': 2, 'message': '正在解析影片串流與準備下載...'})

    if filename_override:
        safe_base = subtitle_service.sanitize_filename_part(filename_override)
        outtmpl = os.path.join(target_dir, f"{safe_base}.%(ext)s")
    elif quality == 'audio_mp3':
        outtmpl = os.path.join(target_dir, '%(title)s_[MP3].%(ext)s')
    elif quality == 'audio_m4a':
        outtmpl = os.path.join(target_dir, '%(title)s_[M4A].%(ext)s')
    elif quality == 'audio_raw':
        outtmpl = os.path.join(target_dir, '%(title)s.%(ext)s')
    elif quality == 'best' or not quality:
        outtmpl = os.path.join(target_dir, '%(title)s_[%(height)sp].%(ext)s')
    else:
        outtmpl = os.path.join(target_dir, f'%(title)s_[{quality}p].%(ext)s')

    extra_opts = {
        'outtmpl': outtmpl,
        'windowsfilenames': True,
        'noplaylist': True,
    }

    if quality == 'audio_mp3':
        extra_opts['format'] = 'bestaudio/best'
        extra_opts['postprocessors'] = [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '192',
        }]
    elif quality == 'audio_m4a':
        extra_opts['format'] = 'bestaudio[ext=m4a]/bestaudio/best'
    elif quality == 'audio_raw':
        extra_opts['format'] = 'bestaudio[ext=m4a]/bestaudio/best'
    elif quality == 'best' or not quality:
        extra_opts['format'] = 'bestvideo+bestaudio/best'
        extra_opts['merge_output_format'] = 'mp4'
    else:
        try:
            h = int(quality)
            extra_opts['format'] = f'bestvideo[height<={h}]+bestaudio/best[height<={h}]/bestvideo+bestaudio/best'
        except ValueError:
            extra_opts['format'] = 'bestvideo+bestaudio/best'
        extra_opts['merge_output_format'] = 'mp4'

    def progress_hook(d):
        if not progress_queue:
            return
        if d['status'] == 'downloading':
            total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
            downloaded = d.get('downloaded_bytes') or 0
            pct = int(downloaded * 100 / total) if total else 0
            speed = d.get('speed') or 0
            eta = d.get('eta') or 0
            speed_mb = round(speed / (1024 * 1024), 2) if speed else 0
            dl_mb = round(downloaded / (1024 * 1024), 1)
            total_mb = round(total / (1024 * 1024), 1) if total else 0

            msg = f"下載中 {pct}%"
            if total_mb:
                msg += f" ({dl_mb} MB / {total_mb} MB)"
            if speed_mb:
                msg += f" 速度: {speed_mb} MB/s"
            if eta:
                msg += f" 剩餘: {eta}s"
            progress_queue.put({
                'status': 'downloading',
                'percent': pct,
                'downloaded_mb': dl_mb,
                'total_mb': total_mb,
                'speed_mb': speed_mb,
                'eta': eta,
                'message': msg,
            })
        elif d['status'] == 'finished':
            progress_queue.put({
                'status': 'processing',
                'percent': 95,
                'message': '串流下載完成，正在封裝轉檔...',
            })

    extra_opts['progress_hooks'] = [progress_hook]

    def _run_download(effective_cookie):
        def _execute(force_ipv4=False):
            run_extra = dict(extra_opts)
            if force_ipv4:
                run_extra['force_ipv4'] = True
            opts = _build_ydl_opts(effective_cookie, run_extra, get_ydl_opts_func, platform=platform)
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(clean_url, download=True)
                raw_filename = ydl.prepare_filename(info)
                base, _ = os.path.splitext(raw_filename)

                if quality == 'audio_mp3':
                    possible = [base + '.mp3', raw_filename]
                elif quality in ('audio_m4a', 'audio_raw'):
                    possible = [base + '.m4a', raw_filename]
                else:
                    possible = [base + '.mp4', base + '.mkv', base + '.webm', raw_filename]

                final_path = next((p for p in possible if os.path.exists(p)), None)
                if not final_path:
                    candidates = [
                        os.path.join(target_dir, f)
                        for f in os.listdir(target_dir)
                        if os.path.isfile(os.path.join(target_dir, f))
                    ]
                    if not candidates:
                        raise FileNotFoundError("找不到下載後的影音檔案")
                    final_path = max(candidates, key=os.path.getmtime)

                return final_path, os.path.basename(final_path), os.path.getsize(final_path)

        try:
            return _execute(force_ipv4=False)
        except Exception as dl_err:
            if _is_http_cdn_retryable(dl_err):
                if progress_queue:
                    progress_queue.put({
                        'status': 'processing',
                        'percent': 10,
                        'message': '⚠️ CDN 節點回傳錯誤，正在切換 IPv4 連線自動重試...',
                    })
                return _execute(force_ipv4=True)
            raise

    return _run_with_cookie_fallback(cookies_browser, _run_download, progress_queue=progress_queue)


def run_smart_transcript(
    url,
    output_dir='',
    cookies_browser='brave',
    fmt='srt',
    preferred_lang='auto',
    auto_ai_fallback=True,
    force_ai=False,
    ai_engine='google_gemini',
    ai_model=None,
    progress_queue=None,
    get_ydl_opts_func=None,
    default_downloads_dir='',
):
    """
    智慧字幕 / AI 逐字稿核心管線：
    1. 極速解析影片資訊與可用字幕軌
    2. 若有字幕且不強制 AI → 毫秒級直抓軌道並轉檔
    3. 若無字幕 (或強制 AI) → 下載 MP3 並交由 AI 分析生成逐字稿
    """
    target_dir = output_dir if output_dir else default_downloads_dir
    os.makedirs(target_dir, exist_ok=True)
    fmt = (fmt or 'srt').lower().lstrip('.')

    def _emit(pct, msg, status='processing'):
        if progress_queue:
            progress_queue.put({'status': status, 'percent': pct, 'message': msg})

    _emit(5, '正在高速解析影片與字幕軌道...')
    info = extract_media_info(url, cookies_browser=cookies_browser, get_ydl_opts_func=get_ydl_opts_func)
    tracks = info['subtitles']['tracks']
    title = info['title']
    platform = info['platform']

    segments = None
    mode = 'subtitle'
    used_lang = preferred_lang
    source_label = '內建字幕直抓'

    # 路徑 A：極速直抓字幕
    if tracks and not force_ai:
        preferred = subtitle_service.pick_preferred_track(tracks, preferred_lang=preferred_lang)
        candidates = [preferred] + [t for t in tracks if t is not preferred]
        for track in candidates:
            try:
                _emit(35, f"發現字幕軌 [{track['label']}]，正在極速擷取...")
                segments = subtitle_service.fetch_and_parse_subtitle(
                    track['url'], ext=track.get('ext', 'json3'), platform=platform
                )
                used_lang = track['lang']
                source_label = f"內建字幕直抓 ({track['label']})"
                break
            except Exception as sub_err:
                logger.warning(f"字幕軌 {track.get('lang')} 抓取失敗，嘗試下一軌: {sub_err}")

    # 路徑 B：無字幕 → 自動下載 MP3 並由 AI 分析生成逐字稿
    mp3_path = None
    mp3_filename = None
    if not segments:
        if not auto_ai_fallback and not force_ai:
            raise ValueError(f"影片「{title}」沒有內建字幕，且未啟用無字幕 AI 轉錄。")

        reason = "已強制啟用 AI 轉錄" if force_ai else "偵測到無內建字幕"
        _emit(15, f"{reason}，正在下載 MP3 音訊...")

        def _dl_progress_proxy(q):
            pass

        # 使用子佇列轉發 MP3 下載進度 (15% -> 55%)
        sub_q = queue.Queue()
        dl_holder = {}

        def _dl_worker():
            try:
                dl_holder['res'] = download_media(
                    url,
                    quality='audio_mp3',
                    output_dir=target_dir,
                    cookies_browser=cookies_browser,
                    progress_queue=sub_q,
                    get_ydl_opts_func=get_ydl_opts_func,
                    default_downloads_dir=default_downloads_dir,
                )
            except Exception as ex:
                dl_holder['err'] = ex
            finally:
                sub_q.put(None)

        t = threading.Thread(target=_dl_worker, daemon=True)
        t.start()
        while True:
            item = sub_q.get()
            if item is None:
                break
            if item.get('status') in ('downloading', 'processing'):
                mapped_pct = 15 + int((item.get('percent', 0) / 100) * 40)
                _emit(mapped_pct, f"MP3 下載：{item.get('message', '')}")
        t.join()

        if 'err' in dl_holder:
            raise dl_holder['err']

        mp3_path, mp3_filename, _ = dl_holder['res']
        _emit(60, f"MP3 準備就緒 ({mp3_filename})，正在進行 AI 語音辨識分析...")

        def _ai_cb(ai_msg):
            _emit(75, ai_msg)

        segments, engine_used = ai_transcriber.transcribe_audio(
            mp3_path,
            engine=ai_engine,
            language=preferred_lang if preferred_lang != 'auto' else None,
            model=ai_model,
            progress_callback=_ai_cb,
        )
        if not segments:
            raise RuntimeError("AI 語音辨識未產出任何逐字稿內容")

        mode = f"ai_{engine_used}"
        used_lang = preferred_lang if preferred_lang != 'auto' else 'ai-transcript'
        source_label = f"MP3 + AI 逐字稿 ({engine_used})"

    _emit(92, f"正在轉檔輸出為 {fmt.upper()}...")
    content = subtitle_service.format_segments(
        segments,
        fmt=fmt,
        meta={
            'title': title,
            'url': info.get('webpage_url') or url,
            'platform': platform,
            'uploader': info.get('uploader', ''),
            'lang': used_lang,
            'source_label': source_label,
        },
    )
    out_path, out_filename, file_size = subtitle_service.save_subtitle_file(
        content, title, used_lang, fmt, target_dir
    )

    return {
        'status': 'finished',
        'percent': 100,
        'mode': mode,
        'platform': platform,
        'title': title,
        'lang': used_lang,
        'format': fmt,
        'source_label': source_label,
        'segment_count': len(segments),
        'filename': out_filename,
        'path': out_path,
        'size': file_size,
        'mp3_path': mp3_path,
        'mp3_filename': mp3_filename,
        'content': content,
        'message': f"完成 ({source_label})：{out_filename}",
    }


def register_media_routes(app, get_ydl_opts_func, default_downloads_dir):
    """註冊統一媒體/字幕/AI逐字稿 API 路由（並向後相容舊 yt-downloader 路由）。"""

    @app.route('/api/media/ai-status', methods=['GET'])
    def api_media_ai_status():
        return jsonify({'success': True, 'status': ai_transcriber.get_ai_engine_status()})

    @app.route('/api/media/ai-config', methods=['POST'])
    def api_media_ai_config():
        data = request.get_json() or {}
        google_api_key = (data.get('google_api_key') or '').strip()
        persist_env = bool(data.get('persist_env', True))
        try:
            status = ai_transcriber.set_google_api_key(google_api_key, persist_env=persist_env)
            return jsonify({'success': True, 'status': status})
        except Exception as e:
            return jsonify({'error': str(e)}), 400

    @app.route('/api/media/inspect', methods=['GET', 'POST'])
    @app.route('/api/yt-video-info', methods=['GET', 'POST'])
    def api_media_inspect():
        if request.method == 'POST':
            data = request.get_json() or {}
            url = (data.get('url') or '').strip()
            cookies_browser = (data.get('cookies_browser') or 'brave').strip()
        else:
            url = (request.args.get('url') or '').strip()
            cookies_browser = (request.args.get('cookies_browser') or 'brave').strip()

        if not url:
            return jsonify({'error': '請提供 YouTube 或 Bilibili 影片網址'}), 400
        try:
            info = extract_media_info(url, cookies_browser, get_ydl_opts_func)
            return jsonify({'success': True, 'info': info})
        except Exception as e:
            clean_msg = _clean_error_message(e)
            logger.error(f"解析影片資訊失敗: {clean_msg}")
            return jsonify({'error': clean_msg}), 500

    @app.route('/api/media/batch-inspect', methods=['POST'])
    def api_media_batch_inspect():
        data = request.get_json() or {}
        urls = [u.strip() for u in (data.get('urls') or []) if u and u.strip()]
        cookies_browser = (data.get('cookies_browser') or 'brave').strip()
        if not urls:
            return jsonify({'error': '請至少提供一個影片網址'}), 400

        results = [None] * len(urls)
        max_workers = min(6, len(urls))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            future_map = {
                pool.submit(extract_media_info, u, cookies_browser, get_ydl_opts_func): idx
                for idx, u in enumerate(urls)
            }
            for fut in as_completed(future_map):
                idx = future_map[fut]
                try:
                    results[idx] = {'success': True, 'url': urls[idx], 'info': fut.result()}
                except Exception as e:
                    results[idx] = {'success': False, 'url': urls[idx], 'error': str(e)}

        return jsonify({'success': True, 'count': len(results), 'results': results})

    @app.route('/api/media/subtitle', methods=['POST'])
    def api_media_subtitle():
        data = request.get_json() or {}
        track_url = (data.get('track_url') or '').strip()
        ext = (data.get('ext') or 'json3').strip()
        platform = (data.get('platform') or 'youtube').strip()
        fmt = (data.get('format') or 'srt').strip().lower()
        title = (data.get('title') or 'subtitle').strip()
        lang = (data.get('lang') or 'sub').strip()
        source_url = (data.get('url') or '').strip()
        uploader = (data.get('uploader') or '').strip()
        output_dir = (data.get('output_dir') or '').strip()
        save_file = bool(data.get('save_file', True))

        if not track_url:
            return jsonify({'error': '缺少字幕軌道網址 (track_url)'}), 400

        try:
            segments = subtitle_service.fetch_and_parse_subtitle(track_url, ext=ext, platform=platform)
            content = subtitle_service.format_segments(
                segments,
                fmt=fmt,
                meta={
                    'title': title,
                    'url': source_url,
                    'platform': platform,
                    'uploader': uploader,
                    'lang': lang,
                    'source_label': f'內建字幕直抓 ({lang})',
                },
            )
            resp_data = {
                'success': True,
                'title': title,
                'lang': lang,
                'format': fmt,
                'segment_count': len(segments),
                'content': content,
            }
            if save_file:
                target_dir = output_dir if output_dir else default_downloads_dir
                out_path, out_filename, file_size = subtitle_service.save_subtitle_file(
                    content, title, lang, fmt, target_dir
                )
                resp_data.update({
                    'filename': out_filename,
                    'path': out_path,
                    'size': file_size,
                })
            return jsonify(resp_data)
        except Exception as e:
            logger.error(f"字幕抓取失敗: {e}")
            return jsonify({'error': str(e)}), 500

    @app.route('/api/media/smart-transcript-stream', methods=['GET'])
    def api_media_smart_transcript_stream():
        url = (request.args.get('url') or '').strip()
        if not url:
            return sse_error_response('請提供 YouTube 或 Bilibili 影片網址')

        output_dir = (request.args.get('output_dir') or '').strip()
        cookies_browser = (request.args.get('cookies_browser') or 'brave').strip()
        fmt = (request.args.get('format') or 'srt').strip().lower()
        preferred_lang = (request.args.get('lang') or 'auto').strip()
        auto_ai_fallback = request.args.get('auto_ai', 'true').lower() != 'false'
        force_ai = request.args.get('force_ai', 'false').lower() == 'true'
        ai_engine = (request.args.get('ai_engine') or 'google_gemini').strip()
        ai_model = (request.args.get('ai_model') or '').strip() or None

        def worker(progress_queue):
            res = run_smart_transcript(
                url=url,
                output_dir=output_dir,
                cookies_browser=cookies_browser,
                fmt=fmt,
                preferred_lang=preferred_lang,
                auto_ai_fallback=auto_ai_fallback,
                force_ai=force_ai,
                ai_engine=ai_engine,
                ai_model=ai_model,
                progress_queue=progress_queue,
                get_ydl_opts_func=get_ydl_opts_func,
                default_downloads_dir=default_downloads_dir,
            )
            progress_queue.put(res)

        return sse_stream_response(worker)

    @app.route('/api/media/download-stream', methods=['GET'])
    @app.route('/api/download-yt-video-stream', methods=['GET'])
    def api_media_download_stream():
        url = (request.args.get('url') or '').strip()
        quality = (request.args.get('quality') or 'best').strip()
        output_dir = (request.args.get('output_dir') or '').strip()
        cookies_browser = (request.args.get('cookies_browser') or 'brave').strip()

        if not url:
            return sse_error_response('請提供影片網址')

        target_dir = output_dir if output_dir else default_downloads_dir

        def worker(progress_queue):
            out_path, out_filename, file_size = download_media(
                url, quality, target_dir, cookies_browser, progress_queue,
                get_ydl_opts_func=get_ydl_opts_func,
                default_downloads_dir=default_downloads_dir,
            )
            progress_queue.put({
                'status': 'finished',
                'percent': 100,
                'filename': out_filename,
                'path': out_path,
                'size': file_size,
                'message': '下載完成',
            })

        return sse_stream_response(worker)

    @app.route('/api/media/download', methods=['GET', 'POST'])
    @app.route('/api/download-yt-video', methods=['GET', 'POST'])
    def api_media_download():
        if request.method == 'POST':
            data = request.get_json() or {}
            url = (data.get('url') or '').strip()
            quality = (data.get('quality') or 'best').strip()
            custom_dir = (data.get('output_dir') or '').strip()
            cookies_browser = (data.get('cookies_browser') or 'brave').strip()
        else:
            url = (request.args.get('url') or '').strip()
            quality = (request.args.get('quality') or 'best').strip()
            custom_dir = (request.args.get('output_dir') or '').strip()
            cookies_browser = (request.args.get('cookies_browser') or 'brave').strip()

        if not url:
            return jsonify({'error': '請提供影片網址'}), 400

        target_dir = custom_dir if custom_dir else default_downloads_dir
        try:
            out_path, out_filename, file_size = download_media(
                url, quality, target_dir, cookies_browser, None,
                get_ydl_opts_func=get_ydl_opts_func,
                default_downloads_dir=default_downloads_dir,
            )
            return jsonify({
                'success': True,
                'filename': out_filename,
                'path': out_path,
                'size': file_size,
            })
        except Exception as e:
            logger.error(f"媒體下載失敗: {e}")
            return jsonify({'error': str(e)}), 500
