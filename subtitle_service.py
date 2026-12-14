# -*- coding: utf-8 -*-
"""
極速字幕解析、直抓與多格式轉換模組 (YouTube / Bilibili)

設計原則：
不透過第三方網站，不重跑 yt-dlp 下載磁碟檔；直接從單次 extract_info
取得的字幕軌道 URL 進行毫秒級記憶體抓取與格式轉換，並支援 Bilibili API fallback。
"""
import os
import re
import json
import html
import urllib.parse
import xml.etree.ElementTree as ET
import logging
import requests

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/124.0.0.0 Safari/537.36'
    )
}

BILIBILI_HEADERS = {
    **DEFAULT_HEADERS,
    'Referer': 'https://www.bilibili.com/',
    'Origin': 'https://www.bilibili.com',
}

LANG_LABELS = {
    'zh-hant': '繁體中文',
    'zh-tw': '繁體中文 (台灣)',
    'zh-hk': '繁體中文 (香港)',
    'zh-hans': '簡體中文',
    'zh-cn': '簡體中文',
    'zh': '中文',
    'ai-zh': '中文 (B站 AI 字幕)',
    'en': 'English',
    'en-us': 'English (US)',
    'en-gb': 'English (UK)',
    'ja': '日本語',
    'ko': '한국어',
    'es': 'Español',
    'fr': 'Français',
    'de': 'Deutsch',
}

LANG_PRIORITY = [
    'zh-hant', 'zh-tw', 'zh-hk',
    'zh-hans', 'zh-cn', 'zh', 'ai-zh',
    'en', 'en-us', 'en-gb', 'en-orig',
    'ja', 'ko',
]


def sanitize_filename_part(name, max_len=120):
    """清理檔名中的 Windows/Unix 非法字元與多餘空白。"""
    cleaned = re.sub(r'[\\/*?:"<>|\r\n\t]+', '_', (name or '').strip())
    cleaned = re.sub(r'\s+', ' ', cleaned).strip(' ._')
    if not cleaned:
        return 'untitled'
    return cleaned[:max_len].strip()


def _lang_label(lang_code, orig_name=None, is_auto=False, is_translated=False):
    key = (lang_code or '').lower()
    base = LANG_LABELS.get(key) or orig_name or lang_code or '未知語言'
    if is_translated:
        return f"{base} (即時翻譯)"
    if is_auto and 'AI' not in base and '自動' not in base:
        return f"{base} (自動字幕)"
    return base


def _lang_sort_key(track):
    lang = (track.get('lang') or '').lower()
    is_auto = track.get('is_auto', False)
    is_translated = track.get('is_translated', False)

    # 手動字幕最優先，其次自動字幕，最後即時翻譯
    tier = 2 if is_translated else (1 if is_auto else 0)

    rank = len(LANG_PRIORITY)
    for idx, p in enumerate(LANG_PRIORITY):
        if lang == p or lang.startswith(p + '-'):
            rank = idx
            break
    return (tier, rank, lang)


def _select_best_fmt_item(fmt_list, platform='youtube'):
    """從 yt-dlp 提供的同一語言多種格式中挑選最佳解析格式。"""
    if not fmt_list:
        return None
    if platform == 'bilibili':
        pref = ['json', 'srt', 'vtt', 'ass']
    else:
        pref = ['json3', 'vtt', 'srv3', 'srt', 'ttml']

    by_ext = {}
    for item in fmt_list:
        if not isinstance(item, dict) or not item.get('url'):
            continue
        ext = (item.get('ext') or '').lower()
        if ext not in by_ext:
            by_ext[ext] = item

    for ext in pref:
        if ext in by_ext:
            return by_ext[ext]

    for item in fmt_list:
        if isinstance(item, dict) and item.get('url'):
            return item
    return None


def _build_youtube_translated_url(base_url, target_lang='zh-Hant'):
    parsed = urllib.parse.urlparse(base_url)
    qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    qs['tlang'] = [target_lang]
    new_query = urllib.parse.urlencode(qs, doseq=True)
    return urllib.parse.urlunparse(parsed._replace(query=new_query))


def _normalize_url(url):
    if not url:
        return ''
    if url.startswith('//'):
        return 'https:' + url
    return url


def fetch_bilibili_subtitles_fallback(info, headers=None):
    """
    當 yt-dlp 未回傳 Bilibili 字幕時，直接查詢 B站 player/wbi/v2 API。
    支援取得 CC 字幕與登入 Cookie 後的 B站 AI 字幕。
    """
    bvid = info.get('id') or ''
    webpage_url = info.get('webpage_url') or ''
    if not bvid.startswith('BV'):
        m = re.search(r'(BV[0-9A-Za-z]+)', webpage_url)
        if m:
            bvid = m.group(1)
    if not bvid:
        return []

    req_headers = dict(BILIBILI_HEADERS)
    if headers:
        req_headers.update(headers)

    try:
        view_resp = requests.get(
            'https://api.bilibili.com/x/web-interface/view',
            params={'bvid': bvid},
            headers=req_headers,
            timeout=10,
        )
        view_json = view_resp.json()
        if view_json.get('code') != 0:
            return []
        data = view_json.get('data') or {}
        cid = data.get('cid')
        aid = data.get('aid')
        if not cid:
            return []

        player_resp = requests.get(
            'https://api.bilibili.com/x/player/wbi/v2',
            params={'bvid': bvid, 'aid': aid, 'cid': cid},
            headers=req_headers,
            timeout=10,
        )
        player_json = player_resp.json()
        if player_json.get('code') != 0:
            return []
        subs = (((player_json.get('data') or {}).get('subtitle') or {}).get('subtitles')) or []
        tracks = []
        for s in subs:
            sub_url = _normalize_url(s.get('subtitle_url') or '')
            if not sub_url:
                continue
            lang = s.get('lan') or 'zh-CN'
            is_auto = lang.startswith('ai-') or s.get('type') == 1
            tracks.append({
                'lang': lang,
                'label': _lang_label(lang, s.get('lan_doc'), is_auto=is_auto),
                'is_auto': is_auto,
                'is_translated': False,
                'url': sub_url,
                'ext': 'json',
            })
        return tracks
    except Exception as e:
        logger.debug(f"Bilibili subtitle fallback error for {bvid}: {e}")
        return []


def extract_subtitle_tracks(info, platform='youtube', bilibili_fallback=True):
    """
    從 yt-dlp 的 info 字典標準化提取所有可用字幕軌道。
    回傳：[{lang, label, is_auto, is_translated, url, ext}]
    """
    if not info:
        return []

    tracks = []
    seen_keys = set()

    def _collect(sub_dict, is_auto):
        if not isinstance(sub_dict, dict):
            return
        for lang, fmt_list in sub_dict.items():
            # 跳過 yt-dlp 虛擬 live_chat
            if lang == 'live_chat':
                continue
            best = _select_best_fmt_item(fmt_list, platform=platform)
            if not best:
                continue
            url = _normalize_url(best.get('url'))
            ext = (best.get('ext') or ('json' if platform == 'bilibili' else 'vtt')).lower()
            orig_name = best.get('name')
            key = (lang.lower(), is_auto, False)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            tracks.append({
                'lang': lang,
                'label': _lang_label(lang, orig_name, is_auto=is_auto),
                'is_auto': is_auto,
                'is_translated': False,
                'url': url,
                'ext': ext,
            })

    _collect(info.get('subtitles') or {}, is_auto=False)
    _collect(info.get('automatic_captions') or {}, is_auto=True)

    # 若為 Bilibili 且 yt-dlp 沒有拿到字幕，嘗試 B站官方 player API
    if platform == 'bilibili' and not tracks and bilibili_fallback:
        tracks.extend(fetch_bilibili_subtitles_fallback(info))

    # YouTube 若沒有原生繁中字幕，可附加一條原生 tlang=zh-Hant 即時翻譯軌道（零 AI 成本）
    if platform == 'youtube' and tracks:
        has_hant = any(
            t['lang'].lower() in ('zh-hant', 'zh-tw', 'zh-hk') and not t['is_translated']
            for t in tracks
        )
        if not has_hant:
            # 挑選最佳基底軌道：優先手動，其次自動
            base_candidates = sorted(tracks, key=_lang_sort_key)
            base_track = base_candidates[0] if base_candidates else None
            if base_track and 'youtube.com/api/timedtext' in base_track['url']:
                tracks.append({
                    'lang': 'zh-Hant',
                    'label': _lang_label('zh-Hant', is_translated=True),
                    'is_auto': True,
                    'is_translated': True,
                    'url': _build_youtube_translated_url(base_track['url'], 'zh-Hant'),
                    'ext': base_track['ext'],
                })

    tracks.sort(key=_lang_sort_key)
    return tracks


def pick_preferred_track(tracks, preferred_lang='auto'):
    """依使用者偏好語言或預設優先序挑選最佳字幕軌道。"""
    if not tracks:
        return None
    if preferred_lang and preferred_lang.lower() != 'auto':
        pref = preferred_lang.lower()
        for t in tracks:
            if (t.get('lang') or '').lower() == pref:
                return t
        for t in tracks:
            if (t.get('lang') or '').lower().startswith(pref):
                return t
    sorted_tracks = sorted(tracks, key=_lang_sort_key)
    return sorted_tracks[0]


def _clean_text(text):
    if not text:
        return ''
    text = html.unescape(text)
    # 去除 VTT / XML / ASS 標籤
    text = re.sub(r'<[^>]+>', '', text)
    text = re.sub(r'\{\\[^}]+\}', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def _parse_timestamp(ts_str):
    """支援 HH:MM:SS.mmm, MM:SS.mmm, HH:MM:SS,mmm 等時間碼轉換為秒數 float。"""
    ts_str = (ts_str or '').strip().replace(',', '.')
    parts = ts_str.split(':')
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        return float(parts[0])
    except (ValueError, IndexError):
        return 0.0


def _dedupe_segments(segments):
    """清除空片段與滾動字幕造成的連續重複文本。"""
    cleaned = []
    for seg in segments:
        txt = _clean_text(seg.get('text', ''))
        if not txt:
            continue
        start = max(0.0, float(seg.get('start', 0.0)))
        end = max(start + 0.1, float(seg.get('end', start + 2.0)))

        if cleaned:
            prev = cleaned[-1]
            # 完全重複（常見於 YouTube VTT 雙重顯示）
            if txt == prev['text'] and abs(start - prev['start']) < 1.5:
                prev['end'] = max(prev['end'], end)
                continue
            # 前一句成為後一句的前綴（滾動字幕重疊）
            if txt.startswith(prev['text']) and len(txt) > len(prev['text']) and (start - prev['start']) < 2.5:
                txt = txt[len(prev['text']):].strip()
                if not txt:
                    continue
        cleaned.append({'start': round(start, 3), 'end': round(end, 3), 'text': txt})
    return cleaned


def parse_youtube_json3(raw_text):
    data = json.loads(raw_text)
    segments = []
    for ev in data.get('events') or []:
        segs = ev.get('segs')
        if not segs:
            continue
        text = ''.join(s.get('utf8', '') for s in segs).strip()
        if not text:
            continue
        t_start = (ev.get('tStartMs') or 0) / 1000.0
        d_ms = ev.get('dDurationMs')
        t_end = (ev.get('tStartMs', 0) + (d_ms if d_ms else 2000)) / 1000.0
        segments.append({'start': t_start, 'end': t_end, 'text': text})
    return _dedupe_segments(segments)


def parse_bilibili_json(raw_text):
    data = json.loads(raw_text)
    body = data.get('body') if isinstance(data, dict) else data
    if not isinstance(body, list):
        return []
    segments = []
    for item in body:
        if not isinstance(item, dict):
            continue
        text = item.get('content') or ''
        start = float(item.get('from') or 0.0)
        end = float(item.get('to') or (start + 2.0))
        segments.append({'start': start, 'end': end, 'text': text})
    return _dedupe_segments(segments)


def parse_vtt_or_srt(raw_text):
    lines = raw_text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    segments = []
    time_re = re.compile(
        r'((?:\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{1,3})\s*-->\s*((?:\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{1,3})'
    )
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i].strip()
        m = time_re.search(line)
        if m:
            start = _parse_timestamp(m.group(1))
            end = _parse_timestamp(m.group(2))
            i += 1
            text_lines = []
            while i < n and lines[i].strip() != '':
                text_lines.append(lines[i].strip())
                i += 1
            joined = ' '.join(text_lines)
            if joined:
                segments.append({'start': start, 'end': end, 'text': joined})
        i += 1
    return _dedupe_segments(segments)


def parse_xml_subtitles(raw_text):
    segments = []
    root = ET.fromstring(raw_text)
    for elem in root.iter():
        tag = elem.tag.split('}')[-1]
        if tag in ('text', 'p'):
            txt = ''.join(elem.itertext()).strip()
            if not txt:
                continue
            if 't' in elem.attrib:  # srv3
                start = float(elem.attrib.get('t', 0)) / 1000.0
                dur = float(elem.attrib.get('d', 2000)) / 1000.0
                end = start + dur
            elif 'start' in elem.attrib:  # srv1
                start = float(elem.attrib.get('start', 0))
                dur = float(elem.attrib.get('dur', 2.0))
                end = start + dur
            else:
                begin = elem.attrib.get('begin', '0s').rstrip('s')
                end_attr = elem.attrib.get('end', '')
                start = _parse_timestamp(begin) if ':' in begin else float(begin or 0)
                if end_attr:
                    e_clean = end_attr.rstrip('s')
                    end = _parse_timestamp(e_clean) if ':' in e_clean else float(e_clean)
                else:
                    end = start + 2.0
            segments.append({'start': start, 'end': end, 'text': txt})
    return _dedupe_segments(segments)


def parse_subtitle_content(raw_text, ext='json3'):
    """將抓回的字幕原始字串解析為標準片段陣列 [{'start', 'end', 'text'}]。"""
    if not raw_text or not raw_text.strip():
        return []
    ext = (ext or '').lower()
    stripped = raw_text.lstrip()

    # 自動偵測 JSON 格式（含 YouTube json3 與 Bilibili json）
    if ext in ('json3', 'json') or stripped.startswith('{') or stripped.startswith('['):
        try:
            data = json.loads(raw_text)
            if isinstance(data, dict) and 'events' in data:
                return parse_youtube_json3(raw_text)
            return parse_bilibili_json(raw_text)
        except Exception:
            pass

    if ext in ('vtt', 'srt') or 'WEBVTT' in stripped[:30] or '-->' in raw_text[:500]:
        return parse_vtt_or_srt(raw_text)

    if ext in ('srv3', 'srv1', 'srv2', 'ttml', 'xml') or stripped.startswith('<'):
        try:
            return parse_xml_subtitles(raw_text)
        except Exception:
            pass

    return parse_vtt_or_srt(raw_text)


def fetch_and_parse_subtitle(track_url, ext='json3', platform='youtube', cookies=None):
    """直接抓取字幕軌道並解析為標準片段陣列。"""
    url = _normalize_url(track_url)
    if not url:
        raise ValueError('字幕軌道 URL 為空')

    headers = dict(BILIBILI_HEADERS if platform == 'bilibili' else DEFAULT_HEADERS)
    resp = requests.get(url, headers=headers, cookies=cookies, timeout=25)
    resp.raise_for_status()
    resp.encoding = resp.encoding or 'utf-8'
    segments = parse_subtitle_content(resp.text, ext=ext)
    if not segments:
        raise ValueError('字幕內容為空或無法解析')
    return segments


def _format_ts_srt(seconds):
    ms = int(round(max(0.0, seconds) * 1000))
    hours, rem = divmod(ms, 3600000)
    mins, rem = divmod(rem, 60000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{mins:02d}:{secs:02d},{millis:03d}"


def _format_ts_vtt(seconds):
    return _format_ts_srt(seconds).replace(',', '.')


def _format_ts_short(seconds):
    total_sec = int(max(0, seconds))
    hours, rem = divmod(total_sec, 3600)
    mins, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def format_segments(segments, fmt='srt', meta=None):
    """
    將標準片段陣列轉成指定輸出格式：srt / vtt / txt / md。
    """
    fmt = (fmt or 'srt').lower().lstrip('.')
    if fmt == 'srt':
        blocks = []
        for idx, seg in enumerate(segments, 1):
            blocks.append(
                f"{idx}\n"
                f"{_format_ts_srt(seg['start'])} --> {_format_ts_srt(seg['end'])}\n"
                f"{seg['text']}"
            )
        return '\n\n'.join(blocks) + ('\n' if blocks else '')

    if fmt == 'vtt':
        blocks = ['WEBVTT\n']
        for seg in segments:
            blocks.append(
                f"{_format_ts_vtt(seg['start'])} --> {_format_ts_vtt(seg['end'])}\n"
                f"{seg['text']}"
            )
        return '\n\n'.join(blocks) + ('\n' if len(blocks) > 1 else '')

    if fmt == 'txt':
        lines = []
        buf = []
        for seg in segments:
            t = seg['text'].strip()
            if not t:
                continue
            buf.append(t)
            # 若遇句尾標點或累積較長則換段，提高可讀性
            if t.endswith(('。', '！', '？', '.', '!', '?')) or len(' '.join(buf)) >= 180:
                lines.append(' '.join(buf) if re.search(r'[A-Za-z0-9]$', buf[0]) else ''.join(buf))
                buf = []
        if buf:
            lines.append(' '.join(buf) if re.search(r'[A-Za-z0-9]$', buf[0]) else ''.join(buf))
        return '\n\n'.join(lines) + ('\n' if lines else '')

    if fmt == 'md':
        meta = meta or {}
        title = meta.get('title') or '影片逐字稿'
        url = meta.get('url') or ''
        platform = meta.get('platform') or ''
        uploader = meta.get('uploader') or ''
        source_label = meta.get('source_label') or '字幕擷取'
        lang = meta.get('lang') or ''

        header = [f"# {title}", ""]
        if url:
            header.append(f"- **來源網址**: {url}")
        if platform:
            header.append(f"- **平台**: {platform}")
        if uploader:
            header.append(f"- **頻道/作者**: {uploader}")
        if lang:
            header.append(f"- **語言**: {lang}")
        header.append(f"- **生成方式**: {source_label}")
        header.extend(["", "---", "", "## 逐字稿內容", ""])

        body = [f"- `[{_format_ts_short(seg['start'])}]` {seg['text']}" for seg in segments]
        return '\n'.join(header + body) + '\n'

    raise ValueError(f"不支援的字幕輸出格式: {fmt}")


def save_subtitle_file(content, title, lang, fmt, output_dir):
    """將格式化後的字幕或逐字稿寫入指定資料夾。"""
    os.makedirs(output_dir, exist_ok=True)
    fmt = (fmt or 'srt').lower().lstrip('.')
    safe_title = sanitize_filename_part(title or 'subtitle')
    safe_lang = sanitize_filename_part(lang or 'transcript', max_len=30)
    filename = f"{safe_title}_[{safe_lang}].{fmt}"
    path = os.path.join(output_dir, filename)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(content)
    return path, filename, os.path.getsize(path)
