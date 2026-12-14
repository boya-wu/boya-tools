# -*- coding: utf-8 -*-
"""
AI 音訊轉逐字稿引擎 (支援本機 GPU Faster-Whisper 與雲端 OpenRouter / Groq / OpenAI)

當影片無內建字幕時，由下載的 MP3 自動透過 FFmpeg 瘦身 (16kHz 單聲道) 與分段，
再交由最快的可用 AI 引擎產生精準時間軸逐字稿。
"""
import os
import re
import json
import time
import base64
import shutil
import tempfile
import threading
import subprocess
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODEL = 'gemini-3.8-flash'
_ENV_FILE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')

_WHISPER_MODELS = {}
_WHISPER_LOCK = threading.Lock()
_RUNTIME_KEYS = {}
_RUNTIME_KEYS_LOCK = threading.Lock()


def _load_dotenv_key(var_names):
    """從專案根目錄 .env 讀取第一個符合的環境變數值（忽略註解與引號）。"""
    if not os.path.exists(_ENV_FILE_PATH):
        return ''
    try:
        values = {}
        with open(_ENV_FILE_PATH, 'r', encoding='utf-8') as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                k, v = line.split('=', 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k:
                    values[k] = v
        for name in var_names:
            if values.get(name):
                return values[name]
    except Exception as e:
        logger.debug(f"讀取 .env 失敗: {e}")
    return ''


def get_google_api_key(explicit_key=None):
    """依序從傳入參數、執行期記憶、環境變數或 .env 取得 Google Gemini API Key。"""
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    with _RUNTIME_KEYS_LOCK:
        runtime_val = _RUNTIME_KEYS.get('google_gemini', '').strip()
    if runtime_val:
        return runtime_val
    for env_name in ('GEMINI_API_KEY', 'GOOGLE_API_KEY'):
        val = os.environ.get(env_name, '').strip()
        if val:
            return val
    return _load_dotenv_key(('GEMINI_API_KEY', 'GOOGLE_API_KEY'))


def set_google_api_key(api_key, persist_env=True):
    """更新執行期 Google Gemini API Key，並可選擇安全持久化寫入專案 .env。"""
    clean_key = (api_key or '').strip()
    if not clean_key:
        raise ValueError('請輸入有效的 Google API Key')

    with _RUNTIME_KEYS_LOCK:
        _RUNTIME_KEYS['google_gemini'] = clean_key
    os.environ['GEMINI_API_KEY'] = clean_key

    if persist_env:
        existing_lines = []
        if os.path.exists(_ENV_FILE_PATH):
            with open(_ENV_FILE_PATH, 'r', encoding='utf-8') as f:
                existing_lines = f.read().splitlines()

        updated = False
        new_lines = []
        for line in existing_lines:
            stripped = line.strip()
            if stripped and not stripped.startswith('#') and '=' in stripped:
                k, _ = stripped.split('=', 1)
                if k.strip() == 'GEMINI_API_KEY':
                    new_lines.append(f'GEMINI_API_KEY={clean_key}')
                    updated = True
                    continue
            new_lines.append(line)
        if not updated:
            new_lines.append(f'GEMINI_API_KEY={clean_key}')

        with open(_ENV_FILE_PATH, 'w', encoding='utf-8') as f:
            f.write('\n'.join(new_lines) + '\n')

    return get_ai_engine_status()


def _is_faster_whisper_installed():
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def _has_cuda_device():
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def get_ai_engine_status():
    """回傳目前環境可用的 AI 逐字稿引擎狀態。"""
    google_ok = bool(get_google_api_key())
    fw_installed = _is_faster_whisper_installed()
    cuda_ok = _has_cuda_device() if fw_installed else False
    openrouter_ok = bool(os.environ.get('OPENROUTER_API_KEY', '').strip())
    groq_ok = bool(os.environ.get('GROQ_API_KEY', '').strip())
    openai_ok = bool(os.environ.get('OPENAI_API_KEY', '').strip())

    if google_ok:
        default_engine = 'google_gemini'
    elif fw_installed:
        default_engine = 'local_whisper'
    elif openrouter_ok:
        default_engine = 'openrouter'
    elif groq_ok:
        default_engine = 'groq'
    elif openai_ok:
        default_engine = 'openai'
    else:
        default_engine = 'none'

    return {
        'google_gemini_configured': google_ok,
        'google_gemini_model': DEFAULT_GEMINI_MODEL,
        'faster_whisper_installed': fw_installed,
        'cuda_available': cuda_ok,
        'openrouter_configured': openrouter_ok,
        'groq_configured': groq_ok,
        'openai_configured': openai_ok,
        'default_engine': default_engine,
    }


def _probe_duration_seconds(audio_path):
    try:
        cmd = [
            'ffprobe', '-v', 'error',
            '-show_entries', 'format=duration',
            '-of', 'default=noprint_wrappers=1:nokey=1',
            audio_path,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if res.returncode == 0 and res.stdout.strip():
            return float(res.stdout.strip())
    except Exception:
        pass
    return 0.0


def prepare_audio_for_ai(audio_path, chunk_seconds=240, max_chunk_mb=18.0):
    """
    將任意音訊壓縮為 AI ASR 最佳化 MP3 (16kHz, 單聲道, 48kbps)。
    若音訊時長超過 chunk_seconds 或檔案大於 max_chunk_mb，自動切割為多段以供並行加速與精準時間軸辨識。
    回傳：(chunks_list[(path, offset_seconds)], temp_dir)
    """
    if not os.path.exists(audio_path):
        raise FileNotFoundError(f"找不到音訊檔: {audio_path}")

    temp_dir = tempfile.mkdtemp(prefix='boya_ai_asr_')
    optimized_path = os.path.join(temp_dir, 'optimized.mp3')

    cmd = [
        'ffmpeg', '-y', '-i', audio_path,
        '-vn', '-ac', '1', '-ar', '16000', '-b:a', '48k',
        '-map_metadata', '-1',
        optimized_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0 or not os.path.exists(optimized_path):
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise RuntimeError(f"FFmpeg 音訊最佳化失敗: {proc.stderr[-300:]}")

    size_mb = os.path.getsize(optimized_path) / (1024 * 1024)
    total_dur = _probe_duration_seconds(optimized_path)
    if size_mb <= max_chunk_mb and (total_dur <= 0 or total_dur <= chunk_seconds * 1.15):
        return [(optimized_path, 0.0)], temp_dir

    # 超出單檔大小上限，進行無損分段
    pattern = os.path.join(temp_dir, 'chunk_%03d.mp3')
    seg_cmd = [
        'ffmpeg', '-y', '-i', optimized_path,
        '-f', 'segment', '-segment_time', str(chunk_seconds),
        '-c', 'copy', pattern,
    ]
    seg_proc = subprocess.run(seg_cmd, capture_output=True, text=True, timeout=600)
    if seg_proc.returncode != 0:
        return [(optimized_path, 0.0)], temp_dir

    chunk_files = sorted(
        os.path.join(temp_dir, f)
        for f in os.listdir(temp_dir)
        if f.startswith('chunk_') and f.endswith('.mp3')
    )
    if not chunk_files:
        return [(optimized_path, 0.0)], temp_dir

    chunks = []
    offset = 0.0
    for cf in chunk_files:
        chunks.append((cf, offset))
        dur = _probe_duration_seconds(cf)
        offset += dur if dur > 0 else float(chunk_seconds)

    return chunks, temp_dir


def _get_whisper_model(model_size='small'):
    from faster_whisper import WhisperModel

    use_cuda = _has_cuda_device()
    key = (model_size, 'cuda' if use_cuda else 'cpu')
    with _WHISPER_LOCK:
        if key in _WHISPER_MODELS:
            return _WHISPER_MODELS[key]

        if use_cuda:
            try:
                model = WhisperModel(model_size, device='cuda', compute_type='float16')
                _WHISPER_MODELS[key] = model
                return model
            except Exception as e:
                logger.warning(f"CUDA Faster-Whisper 初始化失敗，降級使用 CPU int8: {e}")

        cpu_key = (model_size, 'cpu')
        if cpu_key in _WHISPER_MODELS:
            return _WHISPER_MODELS[cpu_key]
        model = WhisperModel(model_size, device='cpu', compute_type='int8')
        _WHISPER_MODELS[cpu_key] = model
        return model


def _transcribe_local_whisper(chunks, language=None, model_size='small', progress_callback=None):
    model = _get_whisper_model(model_size or 'small')
    lang_arg = None if (not language or language == 'auto') else language.split('-')[0]

    all_segments = []
    total_chunks = len(chunks)
    for idx, (chunk_path, offset) in enumerate(chunks):
        if progress_callback:
            progress_callback(f"本機 Faster-Whisper 辨識中 ({idx + 1}/{total_chunks})...")
        try:
            segs, _info = model.transcribe(
                chunk_path,
                language=lang_arg,
                vad_filter=True,
                beam_size=5,
            )
            for s in segs:
                text = (s.text or '').strip()
                if text:
                    all_segments.append({
                        'start': round(offset + float(s.start), 3),
                        'end': round(offset + float(s.end), 3),
                        'text': text,
                    })
        except Exception as e:
            # 推論階段若仍遇 CUDA DLL 問題，自動切換 CPU 重試
            if 'cublas' in str(e).lower() or 'cudnn' in str(e).lower() or 'cuda' in str(e).lower():
                logger.warning(f"CUDA 推論異常，自動切換 CPU int8 重試: {e}")
                from faster_whisper import WhisperModel
                cpu_model = WhisperModel(model_size or 'small', device='cpu', compute_type='int8')
                segs, _info = cpu_model.transcribe(chunk_path, language=lang_arg, vad_filter=True)
                for s in segs:
                    text = (s.text or '').strip()
                    if text:
                        all_segments.append({
                            'start': round(offset + float(s.start), 3),
                            'end': round(offset + float(s.end), 3),
                            'text': text,
                        })
            else:
                raise
    return all_segments


def _parse_ai_timestamped_text(raw_text, offset_seconds=0.0):
    """解析 AI 回傳的 `[MM:SS] 文字` 或 `[HH:MM:SS] 文字` 逐字稿為標準片段。"""
    lines = [ln.strip() for ln in (raw_text or '').splitlines() if ln.strip()]
    ts_re = re.compile(r'^\[?(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:[.,]\d+)?\]?\s*[-–:]?\s*(.+)$')
    parsed = []

    for ln in lines:
        m = ts_re.match(ln)
        if m:
            hrs = int(m.group(1) or 0)
            mins = int(m.group(2))
            secs = int(m.group(3))
            start_sec = offset_seconds + hrs * 3600 + mins * 60 + secs
            text = m.group(4).strip()
            if text:
                parsed.append({'start': float(start_sec), 'end': float(start_sec + 4.0), 'text': text})
        elif parsed:
            parsed[-1]['text'] = (parsed[-1]['text'] + ' ' + ln).strip()

    # 補齊合理的 end 時間為下一句的 start
    for i in range(len(parsed) - 1):
        if parsed[i + 1]['start'] > parsed[i]['start']:
            parsed[i]['end'] = parsed[i + 1]['start']

    if not parsed and raw_text and raw_text.strip():
        # 若模型沒有附帶時間戳，依行切分保底回傳
        clean_lines = [ln for ln in lines if not ln.startswith('```')]
        cur = offset_seconds
        for ln in clean_lines:
            parsed.append({'start': cur, 'end': cur + 5.0, 'text': ln})
            cur += 5.0

    return parsed


def _build_transcription_prompt(language=None):
    lang_hint = (
        "請以繁體中文輸出（專有名詞保留原文）"
        if (not language or 'zh' in language.lower() or language == 'auto')
        else f"請以 {language} 輸出"
    )
    return (
        "請將這段音訊完整、精準地轉寫為逐字稿，不要遺漏內容也不要加入解釋前言。\n"
        f"{lang_hint}。\n"
        "請使用 `[MM:SS] 內容` 的格式逐句或逐段換行輸出，例如：\n"
        "[00:00] 大家好，今天我們要介紹...\n"
        "[00:12] 首先我們來看第一個步驟..."
    )


def _transcribe_google_gemini(chunks, language=None, model=None, api_key=None, progress_callback=None):
    key = get_google_api_key(api_key)
    if not key:
        raise ValueError("尚未設定 Google API Key (GEMINI_API_KEY / GOOGLE_API_KEY)")

    model_name = (model or DEFAULT_GEMINI_MODEL).strip()
    if model_name.startswith('models/'):
        model_name = model_name[len('models/'):]

    prompt = _build_transcription_prompt(language)
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
    headers = {
        'x-goog-api-key': key,
        'Content-Type': 'application/json',
    }

    total_chunks = len(chunks)
    if progress_callback:
        progress_callback(f"Google Gemini ({model_name}) 並行轉錄 {total_chunks} 段音訊中...")

    def _process_chunk(idx, chunk_path, offset):
        with open(chunk_path, 'rb') as f:
            b64_audio = base64.b64encode(f.read()).decode('ascii')

        payload = {
            'contents': [
                {
                    'parts': [
                        {'text': prompt},
                        {'inline_data': {'mime_type': 'audio/mp3', 'data': b64_audio}},
                    ]
                }
            ],
            'generationConfig': {
                'temperature': 0.1,
            },
        }
        resp = None
        for attempt in range(4):
            resp = requests.post(endpoint, headers=headers, json=payload, timeout=180)
            if resp.status_code not in (429, 500, 502, 503):
                break
            if attempt < 3:
                wait_sec = 2 * (2 ** attempt)
                logger.warning(f"Gemini API 回傳 {resp.status_code} (第 {idx + 1} 段)，{wait_sec}s 後自動重試...")
                time.sleep(wait_sec)
        if resp.status_code >= 400:
            raise RuntimeError(f"Google Gemini API 錯誤 ({resp.status_code}): {resp.text[:300]}")

        data = resp.json()
        candidates = data.get('candidates') or []
        parts = ((candidates[0].get('content') or {}).get('parts') or []) if candidates else []
        content = '\n'.join(p.get('text', '') for p in parts if isinstance(p, dict) and p.get('text'))
        return idx, _parse_ai_timestamped_text(content, offset_seconds=offset)

    results = [None] * total_chunks
    max_workers = min(3, total_chunks)
    completed = 0
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_process_chunk, idx, cp, off) for idx, (cp, off) in enumerate(chunks)]
        for fut in as_completed(futures):
            idx, segs = fut.result()
            results[idx] = segs
            completed += 1
            if progress_callback:
                progress_callback(f"Google Gemini ({model_name}) 已完成 {completed}/{total_chunks} 段...")

    all_segments = []
    for segs in results:
        if segs:
            all_segments.extend(segs)
    return all_segments


def _transcribe_openrouter(chunks, language=None, model=None, api_key=None, progress_callback=None):
    key = (api_key or os.environ.get('OPENROUTER_API_KEY') or '').strip()
    if not key:
        raise ValueError("尚未設定 OPENROUTER_API_KEY 環境變數")

    model_name = (model or 'google/gemini-2.5-flash').strip()
    prompt = _build_transcription_prompt(language)

    all_segments = []
    total_chunks = len(chunks)
    for idx, (chunk_path, offset) in enumerate(chunks):
        if progress_callback:
            progress_callback(f"OpenRouter ({model_name}) AI 轉錄中 ({idx + 1}/{total_chunks})...")

        with open(chunk_path, 'rb') as f:
            b64_audio = base64.b64encode(f.read()).decode('ascii')

        payload = {
            'model': model_name,
            'messages': [
                {
                    'role': 'user',
                    'content': [
                        {'type': 'text', 'text': prompt},
                        {'type': 'input_audio', 'input_audio': {'data': b64_audio, 'format': 'mp3'}},
                    ],
                }
            ],
            'temperature': 0.1,
        }
        headers = {
            'Authorization': f"Bearer {key}",
            'Content-Type': 'application/json',
        }
        resp = requests.post(
            'https://openrouter.ai/api/v1/chat/completions',
            headers=headers,
            json=payload,
            timeout=180,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"OpenRouter API 錯誤 ({resp.status_code}): {resp.text[:300]}")

        data = resp.json()
        choices = data.get('choices') or []
        content = ''
        if choices:
            msg = choices[0].get('message') or {}
            content = msg.get('content') or ''
            if isinstance(content, list):
                content = '\n'.join(part.get('text', '') for part in content if isinstance(part, dict))

        segs = _parse_ai_timestamped_text(content, offset_seconds=offset)
        all_segments.extend(segs)

    return all_segments


def _transcribe_whisper_api(chunks, provider='groq', language=None, api_key=None, progress_callback=None):
    if provider == 'groq':
        key = (api_key or os.environ.get('GROQ_API_KEY') or '').strip()
        endpoint = 'https://api.groq.com/openai/v1/audio/transcriptions'
        model_name = 'whisper-large-v3-turbo'
    else:
        key = (api_key or os.environ.get('OPENAI_API_KEY') or '').strip()
        endpoint = 'https://api.openai.com/v1/audio/transcriptions'
        model_name = 'whisper-1'

    if not key:
        raise ValueError(f"尚未設定 {provider.upper()}_API_KEY")

    lang_arg = None if (not language or language == 'auto') else language.split('-')[0]
    all_segments = []
    total_chunks = len(chunks)

    for idx, (chunk_path, offset) in enumerate(chunks):
        if progress_callback:
            progress_callback(f"{provider.upper()} Whisper API 轉錄中 ({idx + 1}/{total_chunks})...")

        form_data = {
            'model': model_name,
            'response_format': 'verbose_json',
        }
        if lang_arg:
            form_data['language'] = lang_arg

        with open(chunk_path, 'rb') as f:
            resp = requests.post(
                endpoint,
                headers={'Authorization': f"Bearer {key}"},
                data=form_data,
                files={'file': (os.path.basename(chunk_path), f, 'audio/mpeg')},
                timeout=180,
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"{provider.upper()} API 錯誤 ({resp.status_code}): {resp.text[:300]}")

        res = resp.json()
        segs = res.get('segments') or []
        if segs:
            for s in segs:
                txt = (s.get('text') or '').strip()
                if txt:
                    all_segments.append({
                        'start': round(offset + float(s.get('start', 0)), 3),
                        'end': round(offset + float(s.get('end', 0)), 3),
                        'text': txt,
                    })
        elif res.get('text'):
            all_segments.append({
                'start': offset,
                'end': offset + 10.0,
                'text': res['text'].strip(),
            })

    return all_segments


def transcribe_audio(
    audio_path,
    engine='google_gemini',
    language=None,
    model=None,
    api_key=None,
    progress_callback=None,
):
    """
    對音訊檔執行 AI 逐字稿轉錄。
    回傳：(segments, engine_used)
    """
    status = get_ai_engine_status()
    chosen = (engine or 'google_gemini').lower()
    if chosen == 'auto':
        if status['google_gemini_configured']:
            chosen = 'google_gemini'
        elif status['faster_whisper_installed']:
            chosen = 'local_whisper'
        elif status['openrouter_configured']:
            chosen = 'openrouter'
        elif status['groq_configured']:
            chosen = 'groq'
        elif status['openai_configured']:
            chosen = 'openai'
        else:
            raise RuntimeError("找不到可用的 AI 轉錄引擎，請設定 Google API Key (GEMINI_API_KEY) 或安裝 faster-whisper")

    if progress_callback:
        progress_callback('正在透過 FFmpeg 最佳化音訊為 16kHz 單聲道...')

    chunks, temp_dir = prepare_audio_for_ai(audio_path)
    try:
        if chosen == 'google_gemini':
            segs = _transcribe_google_gemini(
                chunks, language=language, model=model, api_key=api_key, progress_callback=progress_callback
            )
            return segs, 'google_gemini'

        if chosen == 'local_whisper':
            if not status['faster_whisper_installed']:
                raise RuntimeError("尚未安裝 faster-whisper")
            try:
                segs = _transcribe_local_whisper(
                    chunks, language=language, model_size=model or 'small', progress_callback=progress_callback
                )
                return segs, 'local_whisper'
            except Exception as fw_err:
                # 若本機失敗且雲端金鑰存在，自動降級雲端避免任務中斷
                if status['google_gemini_configured']:
                    logger.warning(f"Faster-Whisper 失敗，自動降級 Google Gemini: {fw_err}")
                    if progress_callback:
                        progress_callback('本機引擎異常，自動切換至 Google Gemini API 繼續轉錄...')
                    segs = _transcribe_google_gemini(
                        chunks, language=language, model=None, api_key=api_key, progress_callback=progress_callback
                    )
                    return segs, 'google_gemini'
                if status['openrouter_configured']:
                    logger.warning(f"Faster-Whisper 失敗，自動降級 OpenRouter: {fw_err}")
                    if progress_callback:
                        progress_callback('本機引擎異常，自動切換至 OpenRouter AI 繼續轉錄...')
                    segs = _transcribe_openrouter(
                        chunks, language=language, model=None, api_key=api_key, progress_callback=progress_callback
                    )
                    return segs, 'openrouter'
                raise

        if chosen == 'openrouter':
            segs = _transcribe_openrouter(
                chunks, language=language, model=model, api_key=api_key, progress_callback=progress_callback
            )
            return segs, 'openrouter'

        if chosen in ('groq', 'openai'):
            segs = _transcribe_whisper_api(
                chunks, provider=chosen, language=language, api_key=api_key, progress_callback=progress_callback
            )
            return segs, chosen

        raise ValueError(f"不支援的 AI 轉錄引擎: {engine}")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
