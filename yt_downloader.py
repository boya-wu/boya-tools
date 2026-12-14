# -*- coding: utf-8 -*-
"""
向後相容層：實際邏輯已整合至 media_downloader.py
"""
import yt_dlp  # noqa: F401 - 保留供舊版測試與呼叫方 patch yt_downloader.yt_dlp.YoutubeDL
from media_downloader import (
    extract_media_info as extract_youtube_video_info,
    download_media as download_youtube_video_stream_helper,
    register_media_routes as register_yt_downloader_routes,
)

__all__ = [
    'yt_dlp',
    'extract_youtube_video_info',
    'download_youtube_video_stream_helper',
    'register_yt_downloader_routes',
]
