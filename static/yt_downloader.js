// =========================================================================
// 統一影音與字幕下載器 (支援 YouTube / Bilibili + DownSub 風格直抓 + 無字幕自動 MP3 AI 逐字稿)
// =========================================================================
document.addEventListener('DOMContentLoaded', () => {
    const ytDlFolderPathInput = document.getElementById('yt-dl-folder-path');
    const ytDlCookiesBrowserSelect = document.getElementById('yt-dl-cookies-browser');
    const ytDlTargetQualitySelect = document.getElementById('yt-dl-target-quality');
    const ytDlQualityHint = document.getElementById('yt-dl-quality-hint');
    const ytDlUrlsInput = document.getElementById('yt-dl-urls');
    const btnYtDlParse = document.getElementById('btn-yt-dl-parse');
    const btnYtDlStart = document.getElementById('btn-yt-dl-start');
    const btnYtDlStop = document.getElementById('btn-yt-dl-stop');

    // 字幕與 AI 逐字稿控制項
    const ytDlSubFormatSelect = document.getElementById('yt-dl-sub-format');
    const ytDlSubLangSelect = document.getElementById('yt-dl-sub-lang');
    const ytDlAiEngineSelect = document.getElementById('yt-dl-ai-engine');
    const ytDlGeminiModelSelect = document.getElementById('yt-dl-gemini-model');
    const ytDlGoogleApiKeyInput = document.getElementById('yt-dl-google-api-key');
    const btnYtDlSaveGoogleKey = document.getElementById('btn-yt-dl-save-google-key');
    const ytDlAiStatusBadge = document.getElementById('yt-dl-ai-status-badge');
    const ytDlAutoAiCheckbox = document.getElementById('yt-dl-auto-ai');
    const ytDlForceAiCheckbox = document.getElementById('yt-dl-force-ai');
    const btnYtDlTranscript = document.getElementById('btn-yt-dl-transcript');

    // 預覽與監控卡片
    const ytDlPreviewCard = document.getElementById('yt-dl-preview-card');
    const ytDlPreviewPlatform = document.getElementById('yt-dl-preview-platform');
    const ytDlPreviewThumb = document.getElementById('yt-dl-preview-thumb');
    const ytDlPreviewTitle = document.getElementById('yt-dl-preview-title');
    const ytDlPreviewUploader = document.getElementById('yt-dl-preview-uploader');
    const ytDlPreviewDuration = document.getElementById('yt-dl-preview-duration');
    const ytDlPreviewStatus = document.getElementById('yt-dl-preview-status');
    const ytDlSubCountBadge = document.getElementById('yt-dl-sub-count-badge');
    const ytDlSubTracksList = document.getElementById('yt-dl-sub-tracks-list');

    const ytDlBatchPreviewBox = document.getElementById('yt-dl-batch-preview-box');
    const ytDlBatchPreviewSummary = document.getElementById('yt-dl-batch-preview-summary');
    const ytDlBatchPreviewList = document.getElementById('yt-dl-batch-preview-list');

    const ytDlTranscriptCard = document.getElementById('yt-dl-transcript-card');
    const ytDlTranscriptTitle = document.getElementById('yt-dl-transcript-title');
    const ytDlTranscriptMeta = document.getElementById('yt-dl-transcript-meta');
    const ytDlTranscriptPreview = document.getElementById('yt-dl-transcript-preview');
    const btnYtDlCopyTranscript = document.getElementById('btn-yt-dl-copy-transcript');
    const btnYtDlDownloadTranscript = document.getElementById('btn-yt-dl-download-transcript');

    const ytDlStatProgress = document.getElementById('yt-dl-stat-progress');
    const ytDlOverallProgressBar = document.getElementById('yt-dl-overall-progress-bar');
    const ytDlStatTotal = document.getElementById('yt-dl-stat-total');
    const ytDlStatSuccess = document.getElementById('yt-dl-stat-success');
    const ytDlStatFailed = document.getElementById('yt-dl-stat-failed');
    const ytDlCompletedCard = document.getElementById('yt-dl-completed-card');
    const ytDlCompletedName = document.getElementById('yt-dl-completed-name');
    const ytDlCompletedSize = document.getElementById('yt-dl-completed-size');
    const ytDlCompletedPath = document.getElementById('yt-dl-completed-path');
    const btnYtDlBrowserDownload = document.getElementById('btn-yt-dl-browser-download');
    const ytDlConsoleOutput = document.getElementById('yt-dl-console-output');
    const btnYtDlClearConsole = document.getElementById('btn-yt-dl-clear-console');

    let isYtDlRunning = false;
    let shouldStopYtDl = false;
    let activeEventSource = null;

    function logToYtDlConsole(msg) {
        if (!ytDlConsoleOutput) return;
        const time = new Date().toLocaleTimeString();
        const line = document.createElement('div');
        line.textContent = `[${time}] ${msg}`;
        ytDlConsoleOutput.appendChild(line);
        ytDlConsoleOutput.scrollTop = ytDlConsoleOutput.scrollHeight;
    }

    function escapeHtml(str) {
        return String(str || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function parseInputUrls() {
        if (!ytDlUrlsInput) return [];
        return ytDlUrlsInput.value
            .split('\n')
            .map(l => l.trim())
            .filter(l => l.length > 0);
    }

    function bindRememberSelect(el, key, isCheckbox = false) {
        if (!el) return;
        const saved = localStorage.getItem(key);
        if (saved !== null) {
            if (isCheckbox) el.checked = saved === 'true';
            else el.value = saved;
        }
        el.addEventListener('change', () => {
            localStorage.setItem(key, isCheckbox ? String(el.checked) : el.value.trim());
        });
    }

    bindRememberSelect(ytDlFolderPathInput, 'yt-dl-folder-path');
    if (ytDlCookiesBrowserSelect && !localStorage.getItem('yt-dl-brave-default-migrated')) {
        localStorage.setItem('yt-dl-cookies-browser', 'brave');
        localStorage.setItem('yt-dl-brave-default-migrated', 'true');
    }
    bindRememberSelect(ytDlCookiesBrowserSelect, 'yt-dl-cookies-browser');
    bindRememberSelect(ytDlTargetQualitySelect, 'yt-dl-target-quality');
    bindRememberSelect(ytDlSubFormatSelect, 'yt-dl-sub-format');
    bindRememberSelect(ytDlSubLangSelect, 'yt-dl-sub-lang');
    if (localStorage.getItem('yt-dl-ai-engine') === 'auto' && !localStorage.getItem('yt-dl-google-default-migrated')) {
        localStorage.setItem('yt-dl-ai-engine', 'google_gemini');
        localStorage.setItem('yt-dl-google-default-migrated', 'true');
    }
    bindRememberSelect(ytDlAiEngineSelect, 'yt-dl-ai-engine');
    if (ytDlGeminiModelSelect) {
        const savedModel = localStorage.getItem('yt-dl-gemini-model');
        const validOptions = Array.from(ytDlGeminiModelSelect.options).map(o => o.value);
        if (savedModel && !validOptions.includes(savedModel)) {
            localStorage.setItem('yt-dl-gemini-model', 'gemini-3.8-flash');
        }
    }
    bindRememberSelect(ytDlGeminiModelSelect, 'yt-dl-gemini-model');
    bindRememberSelect(ytDlAutoAiCheckbox, 'yt-dl-auto-ai', true);
    bindRememberSelect(ytDlForceAiCheckbox, 'yt-dl-force-ai', true);

    if (btnYtDlClearConsole) {
        btnYtDlClearConsole.addEventListener('click', () => {
            if (ytDlConsoleOutput) ytDlConsoleOutput.textContent = '[系統] 日誌已清除。\n';
        });
    }

    // 查詢可用 AI 逐字稿引擎狀態
    async function refreshAiStatus() {
        if (!ytDlAiStatusBadge) return;
        try {
            const resp = await fetch('/api/media/ai-status');
            const data = await resp.json();
            if (!data.success) return;
            const st = data.status || {};
            const labels = [];
            if (st.google_gemini_configured) {
                labels.push('Google Gemini 就緒');
            }
            if (st.faster_whisper_installed) {
                labels.push(st.cuda_available ? 'GPU Whisper' : 'CPU Whisper');
            }
            if (st.openrouter_configured) {
                labels.push('OpenRouter');
            }
            if (st.groq_configured) labels.push('Groq');
            if (st.openai_configured) labels.push('OpenAI');

            if (st.google_gemini_configured) {
                ytDlAiStatusBadge.textContent = 'Google Gemini 就緒';
                ytDlAiStatusBadge.style.background = 'rgba(16,185,129,0.12)';
                ytDlAiStatusBadge.style.color = 'var(--status-success)';
                if (ytDlGoogleApiKeyInput) {
                    ytDlGoogleApiKeyInput.placeholder = '已設定 Google API Key (輸入新值可覆寫)';
                }
            } else if (labels.length > 0) {
                ytDlAiStatusBadge.textContent = `缺 Google Key（備援: ${labels[0]}）`;
                ytDlAiStatusBadge.style.background = 'rgba(245,158,11,0.12)';
                ytDlAiStatusBadge.style.color = '#b45309';
            } else {
                ytDlAiStatusBadge.textContent = '請輸入 Google API Key';
                ytDlAiStatusBadge.style.background = 'rgba(225,29,72,0.12)';
                ytDlAiStatusBadge.style.color = 'var(--brand-primary)';
            }
        } catch (e) {
            ytDlAiStatusBadge.textContent = 'AI 狀態未知';
        }
    }
    refreshAiStatus();

    if (btnYtDlSaveGoogleKey) {
        btnYtDlSaveGoogleKey.addEventListener('click', async () => {
            const apiKey = ytDlGoogleApiKeyInput ? ytDlGoogleApiKeyInput.value.trim() : '';
            if (!apiKey) {
                alert('請先輸入 Google Gemini API Key（例如 AIza...）！');
                return;
            }
            const origText = btnYtDlSaveGoogleKey.textContent;
            btnYtDlSaveGoogleKey.disabled = true;
            btnYtDlSaveGoogleKey.textContent = '儲存中...';
            try {
                const resp = await fetch('/api/media/ai-config', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ google_api_key: apiKey, persist_env: true }),
                });
                const data = await resp.json();
                if (!data.success) throw new Error(data.error || '儲存失敗');
                if (ytDlGoogleApiKeyInput) ytDlGoogleApiKeyInput.value = '';
                await refreshAiStatus();
                logToYtDlConsole('[AI 設定] ✅ 已將 Google Gemini API Key 儲存至專案 .env，隨時可使用。');
            } catch (err) {
                logToYtDlConsole(`[AI 設定] ❌ ${err.message}`);
                alert(`儲存 Google API Key 失敗: ${err.message}`);
            } finally {
                btnYtDlSaveGoogleKey.disabled = false;
                btnYtDlSaveGoogleKey.textContent = origText;
            }
        });
    }

    function setTaskButtonsRunning(running) {
        isYtDlRunning = running;
        if (btnYtDlStart) btnYtDlStart.disabled = running;
        if (btnYtDlTranscript) btnYtDlTranscript.disabled = running;
        if (btnYtDlParse) btnYtDlParse.disabled = running;
        if (btnYtDlStop) btnYtDlStop.disabled = !running;
        if (ytDlUrlsInput) ytDlUrlsInput.disabled = running;
        if (ytDlTargetQualitySelect) ytDlTargetQualitySelect.disabled = running;
    }

    function showCompletedFileCard(filename, path, size) {
        if (!ytDlCompletedCard) return;
        const sizeMb = size ? (size / (1024 * 1024)).toFixed(2) : '0.00';
        const sizeDisplay = size && size < 1024 * 1024 ? `${(size / 1024).toFixed(1)} KB` : `${sizeMb} MB`;
        ytDlCompletedCard.style.display = 'block';
        if (ytDlCompletedName) ytDlCompletedName.textContent = filename || '--';
        if (ytDlCompletedSize) ytDlCompletedSize.textContent = sizeDisplay;
        if (ytDlCompletedPath) ytDlCompletedPath.textContent = path || '--';
        if (btnYtDlBrowserDownload && path) {
            btnYtDlBrowserDownload.href = `/api/download-processed?path=${encodeURIComponent(path)}&download_name=${encodeURIComponent(filename)}`;
            btnYtDlBrowserDownload.download = filename;
        }
    }

    function showTranscriptPreview(title, metaText, content, filename, path) {
        if (!ytDlTranscriptCard) return;
        ytDlTranscriptCard.style.display = 'block';
        if (ytDlTranscriptTitle) ytDlTranscriptTitle.textContent = title || '--';
        if (ytDlTranscriptMeta) ytDlTranscriptMeta.textContent = metaText || '';
        if (ytDlTranscriptPreview) ytDlTranscriptPreview.value = content || '';
        if (btnYtDlDownloadTranscript) {
            if (path && filename) {
                btnYtDlDownloadTranscript.href = `/api/download-processed?path=${encodeURIComponent(path)}&download_name=${encodeURIComponent(filename)}`;
                btnYtDlDownloadTranscript.download = filename;
                btnYtDlDownloadTranscript.style.display = 'inline-flex';
            } else {
                btnYtDlDownloadTranscript.style.display = 'none';
            }
        }
        if (window.lucide) window.lucide.createIcons();
    }

    if (btnYtDlCopyTranscript) {
        btnYtDlCopyTranscript.addEventListener('click', async () => {
            const text = ytDlTranscriptPreview ? ytDlTranscriptPreview.value : '';
            if (!text) return;
            try {
                await navigator.clipboard.writeText(text);
                const old = btnYtDlCopyTranscript.innerHTML;
                btnYtDlCopyTranscript.innerHTML = '<i data-lucide="check"></i> 已複製！';
                if (window.lucide) window.lucide.createIcons();
                setTimeout(() => {
                    btnYtDlCopyTranscript.innerHTML = old;
                    if (window.lucide) window.lucide.createIcons();
                }, 1500);
            } catch (e) {
                alert('複製失敗，請手動選取預覽區文字複製。');
            }
        });
    }

    // 渲染單一影片的 DownSub 風格字幕軌道列表
    function renderSubtitleTracks(info) {
        if (!ytDlSubTracksList) return;
        const tracks = (info.subtitles && info.subtitles.tracks) ? info.subtitles.tracks : [];
        if (ytDlSubCountBadge) {
            ytDlSubCountBadge.textContent = tracks.length > 0 ? `共 ${tracks.length} 條字幕軌` : '無內建字幕';
        }

        if (tracks.length === 0) {
            ytDlSubTracksList.innerHTML = `
                <div style="padding: 0.65rem 0.8rem; border-radius: 6px; background: rgba(245, 158, 11, 0.1); color: #b45309; font-size: 0.84rem;">
                    ⚠️ 此影片目前沒有偵測到內建字幕。點擊左側 <strong>「⚡ 智慧取得字幕 / AI 逐字稿」</strong> 將自動下載 MP3 並交由 AI 生成逐字稿！
                </div>
            `;
            return;
        }

        ytDlSubTracksList.innerHTML = '';
        tracks.forEach((track) => {
            const row = document.createElement('div');
            row.className = 'sub-track-row';

            const tagText = track.is_translated ? '即時翻譯' : (track.is_auto ? '自動字幕' : '手動字幕');
            row.innerHTML = `
                <div class="sub-track-info">
                    <span>${escapeHtml(track.label)}</span>
                    <span class="sub-track-tag">${escapeHtml(track.lang)} · ${tagText}</span>
                </div>
                <div class="sub-track-actions">
                    <button class="btn btn-secondary btn-sm" data-fmt="srt">SRT</button>
                    <button class="btn btn-secondary btn-sm" data-fmt="txt">TXT</button>
                    <button class="btn btn-secondary btn-sm" data-fmt="md">MD</button>
                    <button class="btn btn-secondary btn-sm" data-fmt="copy">複製</button>
                </div>
            `;

            row.querySelectorAll('button').forEach((btn) => {
                btn.addEventListener('click', async () => {
                    const action = btn.getAttribute('data-fmt');
                    const fmt = action === 'copy' ? (ytDlSubFormatSelect ? ytDlSubFormatSelect.value : 'txt') : action;
                    const outputDir = ytDlFolderPathInput ? ytDlFolderPathInput.value.trim() : '';

                    const origText = btn.textContent;
                    btn.disabled = true;
                    btn.textContent = '...';

                    try {
                        const resp = await fetch('/api/media/subtitle', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({
                                track_url: track.url,
                                ext: track.ext,
                                platform: info.platform,
                                format: fmt,
                                title: info.title,
                                lang: track.lang,
                                url: info.webpage_url,
                                uploader: info.uploader,
                                output_dir: outputDir,
                                save_file: action !== 'copy',
                            }),
                        });
                        const data = await resp.json();
                        if (!data.success) throw new Error(data.error || '字幕抓取失敗');

                        if (action === 'copy') {
                            await navigator.clipboard.writeText(data.content || '');
                            showTranscriptPreview(
                                info.title,
                                `字幕已複製 (${track.label} · ${data.segment_count} 段)`,
                                data.content,
                                null,
                                null
                            );
                            logToYtDlConsole(`[極速字幕] ✅ 已複製 ${track.label} (${data.segment_count} 段) 到剪貼簿`);
                        } else {
                            showTranscriptPreview(
                                info.title,
                                `極速直抓 (${track.label} · ${fmt.toUpperCase()} · ${data.segment_count} 段) | 已儲存: ${data.path}`,
                                data.content,
                                data.filename,
                                data.path
                            );
                            if (ytDlCompletedCard) ytDlCompletedCard.style.display = 'none';
                            logToYtDlConsole(`[極速字幕] ✅ 已儲存 ${data.filename} (${data.segment_count} 段)`);
                        }
                    } catch (err) {
                        logToYtDlConsole(`[極速字幕] ❌ ${err.message}`);
                        alert(`字幕處理失敗: ${err.message}`);
                    } finally {
                        btn.disabled = false;
                        btn.textContent = origText;
                    }
                });
            });

            ytDlSubTracksList.appendChild(row);
        });
    }

    function updatePlatformBadge(platform) {
        if (!ytDlPreviewPlatform) return;
        ytDlPreviewPlatform.className = 'platform-badge';
        if (platform === 'bilibili') {
            ytDlPreviewPlatform.classList.add('platform-bilibili');
            ytDlPreviewPlatform.textContent = 'Bilibili';
        } else if (platform === 'youtube') {
            ytDlPreviewPlatform.classList.add('platform-youtube');
            ytDlPreviewPlatform.textContent = 'YouTube';
        } else {
            ytDlPreviewPlatform.classList.add('platform-other');
            ytDlPreviewPlatform.textContent = platform || 'Video';
        }
    }

    // 步驟 1: 解析單一或多個影片網址 (YouTube / Bilibili)
    async function parseYtVideoInfo(explicitUrl) {
        let urls = explicitUrl ? [explicitUrl] : parseInputUrls();
        if (urls.length === 0) {
            alert('請先在「步驟 1」輸入框貼上 YouTube 或 Bilibili 影片網址！');
            return;
        }

        const cookiesBrowser = ytDlCookiesBrowserSelect ? ytDlCookiesBrowserSelect.value : 'brave';
        if (btnYtDlParse) {
            btnYtDlParse.disabled = true;
            btnYtDlParse.innerHTML = '<i data-lucide="loader" class="spin"></i> 正在極速解析中...';
            if (window.lucide) window.lucide.createIcons();
        }

        try {
            if (urls.length === 1) {
                if (ytDlBatchPreviewBox) ytDlBatchPreviewBox.style.display = 'none';
                const url = urls[0];
                logToYtDlConsole(`[步驟 1: 解析影片] 正在分析: ${url} ...`);
                const resp = await fetch('/api/media/inspect', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ url, cookies_browser: cookiesBrowser }),
                });
                const data = await resp.json();
                if (!data.success) throw new Error(data.error || '無法取得影片資訊');

                const info = data.info;
                const qualities = info.qualities || [];
                const trackCount = (info.subtitles && info.subtitles.count) || 0;

                logToYtDlConsole(`[解析成功] [${info.platform}] 「${info.title}」| ${qualities.length} 種畫質 | ${trackCount} 條字幕軌`);

                if (ytDlPreviewCard) {
                    ytDlPreviewCard.style.display = 'block';
                    updatePlatformBadge(info.platform);
                    if (ytDlPreviewThumb) ytDlPreviewThumb.src = info.thumbnail || '';
                    if (ytDlPreviewTitle) ytDlPreviewTitle.textContent = info.title || '未知標題';
                    if (ytDlPreviewUploader) ytDlPreviewUploader.textContent = info.uploader || '未知頻道';
                    if (ytDlPreviewDuration) ytDlPreviewDuration.textContent = info.duration_str || '--:--';
                    if (ytDlPreviewStatus) {
                        ytDlPreviewStatus.textContent = trackCount > 0
                            ? `✅ 已載入 ${qualities.length} 種畫質與 ${trackCount} 條字幕軌（可直接下方一鍵下載字幕）`
                            : `✅ 已載入 ${qualities.length} 種畫質（無內建字幕，可點擊左側由 MP3 + AI 生成逐字稿）`;
                    }
                    renderSubtitleTracks(info);
                }

                if (ytDlTargetQualitySelect && qualities.length > 0) {
                    ytDlTargetQualitySelect.innerHTML = '';
                    qualities.forEach((q) => {
                        const opt = document.createElement('option');
                        opt.value = q.id;
                        opt.textContent = q.label;
                        ytDlTargetQualitySelect.appendChild(opt);
                    });
                    ytDlTargetQualitySelect.value = 'best';
                    localStorage.setItem('yt-dl-target-quality', 'best');
                    if (ytDlQualityHint) {
                        ytDlQualityHint.style.color = 'var(--status-success)';
                        ytDlQualityHint.textContent = `✅ 已更新為「${info.title}」實際支援的 ${qualities.length} 種格式。`;
                    }
                }
            } else {
                // 多網址並行極速解析
                if (ytDlPreviewCard) ytDlPreviewCard.style.display = 'none';
                logToYtDlConsole(`[批次並行解析] 正在同時解析 ${urls.length} 支影片...`);
                const resp = await fetch('/api/media/batch-inspect', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ urls, cookies_browser: cookiesBrowser }),
                });
                const data = await resp.json();
                if (!data.success) throw new Error(data.error || '批次解析失敗');

                const results = data.results || [];
                let okCount = 0;
                let subCount = 0;
                if (ytDlBatchPreviewBox && ytDlBatchPreviewList) {
                    ytDlBatchPreviewBox.style.display = 'block';
                    ytDlBatchPreviewList.innerHTML = '';
                    results.forEach((item, idx) => {
                        const row = document.createElement('div');
                        row.className = 'sub-track-row';
                        if (item.success) {
                            okCount++;
                            const info = item.info;
                            const tracks = (info.subtitles && info.subtitles.count) || 0;
                            if (tracks > 0) subCount++;
                            row.innerHTML = `
                                <div class="sub-track-info">
                                    <span class="platform-badge platform-${escapeHtml(info.platform)}">${escapeHtml(info.platform)}</span>
                                    <span>${idx + 1}. ${escapeHtml(info.title)}</span>
                                </div>
                                <span class="sub-track-tag" style="color: ${tracks > 0 ? 'var(--status-success)' : '#b45309'};">
                                    ${tracks > 0 ? `有字幕 (${tracks}軌)` : '無字幕 → 將自動 MP3+AI'}
                                </span>
                            `;
                        } else {
                            row.innerHTML = `
                                <div class="sub-track-info" style="color: var(--brand-primary);">
                                    <span>${idx + 1}. ${escapeHtml(item.url)}</span>
                                </div>
                                <span class="sub-track-tag">解析失敗: ${escapeHtml(item.error)}</span>
                            `;
                        }
                        ytDlBatchPreviewList.appendChild(row);
                    });
                    if (ytDlBatchPreviewSummary) {
                        ytDlBatchPreviewSummary.textContent = `成功 ${okCount}/${results.length} · 有字幕 ${subCount} · 需 AI 轉錄 ${okCount - subCount}`;
                    }
                }
                logToYtDlConsole(`[批次並行解析完成] 成功 ${okCount}/${results.length}（其中 ${subCount} 支有內建字幕，${okCount - subCount} 支可自動走 MP3+AI）`);
            }
            if (window.lucide) window.lucide.createIcons();
        } catch (err) {
            logToYtDlConsole(`[解析失敗] ❌ ${err.message}`);
            alert(`解析影片失敗: ${err.message}`);
        } finally {
            if (btnYtDlParse) {
                btnYtDlParse.disabled = false;
                btnYtDlParse.innerHTML = '<i data-lucide="search"></i> 解析影片、畫質與字幕 (支援批次)';
                if (window.lucide) window.lucide.createIcons();
            }
        }
    }

    // 暴露全域給「影片搜尋與下載」分頁按鈕呼叫
    window.parseYtVideoInfo = parseYtVideoInfo;

    if (btnYtDlParse) {
        btnYtDlParse.addEventListener('click', () => parseYtVideoInfo());
    }

    function openSseTask(endpointUrl, onProgress) {
        return new Promise((resolve) => {
            const eventSource = new EventSource(endpointUrl);
            activeEventSource = eventSource;

            eventSource.onmessage = (event) => {
                try {
                    const data = JSON.parse(event.data);
                    if (data.status === 'downloading' || data.status === 'processing') {
                        if (onProgress) onProgress(data.percent || 0, data.message || '', data);
                    } else if (data.status === 'finished') {
                        eventSource.close();
                        activeEventSource = null;
                        resolve({ success: true, ...data });
                    } else if (data.status === 'error') {
                        eventSource.close();
                        activeEventSource = null;
                        resolve({ success: false, error: data.message || '任務失敗' });
                    }
                } catch (e) {
                    console.error('Error parsing SSE data:', e);
                }
            };

            eventSource.onerror = () => {
                eventSource.close();
                activeEventSource = null;
                resolve({ success: false, error: '與伺服器的連線中斷或已手動停止' });
            };
        });
    }

    // 步驟 2A: 智慧取得字幕 / 無字幕自動下載 MP3 + AI 逐字稿 (支援批次)
    async function startSmartTranscript() {
        if (isYtDlRunning) {
            alert('目前已有正在進行的任務！');
            return;
        }
        const urls = parseInputUrls();
        if (urls.length === 0) {
            alert('請先在「步驟 1」貼上至少一個 YouTube 或 Bilibili 網址！');
            return;
        }

        const outputDir = ytDlFolderPathInput ? ytDlFolderPathInput.value.trim() : '';
        const cookiesBrowser = ytDlCookiesBrowserSelect ? ytDlCookiesBrowserSelect.value : 'brave';
        const fmt = ytDlSubFormatSelect ? ytDlSubFormatSelect.value : 'srt';
        const lang = ytDlSubLangSelect ? ytDlSubLangSelect.value : 'auto';
        const aiEngine = ytDlAiEngineSelect ? ytDlAiEngineSelect.value : 'google_gemini';
        const aiModel = (aiEngine === 'google_gemini' && ytDlGeminiModelSelect) ? ytDlGeminiModelSelect.value : '';
        const autoAi = ytDlAutoAiCheckbox ? ytDlAutoAiCheckbox.checked : true;
        const forceAi = ytDlForceAiCheckbox ? ytDlForceAiCheckbox.checked : false;

        setTaskButtonsRunning(true);
        shouldStopYtDl = false;
        if (ytDlCompletedCard) ytDlCompletedCard.style.display = 'none';

        if (ytDlStatProgress) ytDlStatProgress.textContent = `處理逐字稿 (0 / ${urls.length})`;
        if (ytDlOverallProgressBar) ytDlOverallProgressBar.style.width = '0%';
        if (ytDlStatTotal) ytDlStatTotal.textContent = urls.length;
        if (ytDlStatSuccess) ytDlStatSuccess.textContent = '0';
        if (ytDlStatFailed) ytDlStatFailed.textContent = '0';

        logToYtDlConsole(`[智慧逐字稿] 啟動任務 (格式: ${fmt.toUpperCase()}, 引擎: ${aiEngine}, 無字幕自動 MP3+AI: ${autoAi ? '開啟' : '關閉'}, 共 ${urls.length} 支)...`);

        let successCount = 0;
        let failedCount = 0;

        for (let i = 0; i < urls.length; i++) {
            if (shouldStopYtDl) break;
            const url = urls[i];
            logToYtDlConsole(`[${i + 1}/${urls.length}] 處理中: ${url}`);

            const progressLineEl = document.createElement('div');
            progressLineEl.style.color = 'var(--text-muted)';
            progressLineEl.style.fontSize = '0.85rem';
            progressLineEl.style.paddingLeft = '1rem';
            progressLineEl.textContent = '    └─ 正在檢查字幕軌道...';
            if (ytDlConsoleOutput) {
                ytDlConsoleOutput.appendChild(progressLineEl);
                ytDlConsoleOutput.scrollTop = ytDlConsoleOutput.scrollHeight;
            }

            const qs = new URLSearchParams({
                url,
                output_dir: outputDir,
                cookies_browser: cookiesBrowser,
                format: fmt,
                lang,
                ai_engine: aiEngine,
                ai_model: aiModel,
                auto_ai: String(autoAi),
                force_ai: String(forceAi),
            }).toString();

            const res = await openSseTask(`/api/media/smart-transcript-stream?${qs}`, (percent, msg) => {
                const overallPct = Math.round(((i + (percent / 100)) / urls.length) * 100);
                if (ytDlOverallProgressBar) ytDlOverallProgressBar.style.width = `${overallPct}%`;
                if (ytDlStatProgress) ytDlStatProgress.textContent = `逐字稿 (${i + 1} / ${urls.length}) - ${percent}%`;
                if (msg) {
                    progressLineEl.textContent = `    └─ ${msg}`;
                    if (ytDlConsoleOutput) ytDlConsoleOutput.scrollTop = ytDlConsoleOutput.scrollHeight;
                }
            });

            if (res.success) {
                successCount++;
                if (ytDlStatSuccess) ytDlStatSuccess.textContent = successCount;
                progressLineEl.style.color = 'var(--status-success)';
                progressLineEl.textContent = `    └─ ✅ ${res.source_label}: ${res.filename} (${res.segment_count} 段)`;
                if (res.mp3_path) {
                    logToYtDlConsole(`       已保存 MP3 音訊: ${res.mp3_path}`);
                }
                logToYtDlConsole(`       已儲存逐字稿: ${res.path}`);

                showTranscriptPreview(
                    res.title,
                    `${res.source_label} · ${res.format.toUpperCase()} · ${res.segment_count} 段 | 檔案: ${res.path}`,
                    res.content,
                    res.filename,
                    res.path
                );
                if (ytDlCompletedCard) ytDlCompletedCard.style.display = 'none';
            } else {
                failedCount++;
                if (ytDlStatFailed) ytDlStatFailed.textContent = failedCount;
                progressLineEl.style.color = 'var(--brand-primary)';
                progressLineEl.textContent = `    └─ ❌ 失敗: ${res.error}`;
            }

            const donePct = Math.round(((i + 1) / urls.length) * 100);
            if (ytDlOverallProgressBar) ytDlOverallProgressBar.style.width = `${donePct}%`;
        }

        setTaskButtonsRunning(false);
        if (shouldStopYtDl) {
            if (ytDlStatProgress) ytDlStatProgress.textContent = '已手動停止';
            logToYtDlConsole('[系統] ⏹️ 逐字稿任務已停止。');
        } else {
            if (ytDlStatProgress) ytDlStatProgress.textContent = '逐字稿完成';
            if (ytDlOverallProgressBar) ytDlOverallProgressBar.style.width = '100%';
            logToYtDlConsole(`[系統] 🎉 逐字稿處理結束！成功: ${successCount}，失敗: ${failedCount}`);
        }
    }

    if (btnYtDlTranscript) {
        btnYtDlTranscript.addEventListener('click', startSmartTranscript);
    }

    // 步驟 3: 開始下載影片 / MP3 (YouTube + Bilibili)
    async function startYtDownload() {
        if (isYtDlRunning) {
            alert('目前已有正在進行的下載任務！');
            return;
        }

        const urls = parseInputUrls();
        if (urls.length === 0) {
            alert('請先在「步驟 1」輸入影片網址！');
            return;
        }

        const outputDir = ytDlFolderPathInput ? ytDlFolderPathInput.value.trim() : '';
        const cookiesBrowser = ytDlCookiesBrowserSelect ? ytDlCookiesBrowserSelect.value : 'brave';
        const quality = ytDlTargetQualitySelect ? ytDlTargetQualitySelect.value : 'best';
        const qualityText = ytDlTargetQualitySelect && ytDlTargetQualitySelect.selectedOptions[0]
            ? ytDlTargetQualitySelect.selectedOptions[0].textContent
            : quality;

        setTaskButtonsRunning(true);
        shouldStopYtDl = false;
        if (ytDlTranscriptCard) ytDlTranscriptCard.style.display = 'none';
        if (ytDlCompletedCard) ytDlCompletedCard.style.display = 'none';

        if (ytDlStatProgress) ytDlStatProgress.textContent = `下載中 (0 / ${urls.length})`;
        if (ytDlOverallProgressBar) ytDlOverallProgressBar.style.width = '0%';
        if (ytDlStatTotal) ytDlStatTotal.textContent = urls.length;
        if (ytDlStatSuccess) ytDlStatSuccess.textContent = '0';
        if (ytDlStatFailed) ytDlStatFailed.textContent = '0';

        logToYtDlConsole(`[啟動] 開始影音下載 (目標畫質: ${qualityText}，共 ${urls.length} 支影片)...`);

        let successCount = 0;
        let failedCount = 0;

        for (let i = 0; i < urls.length; i++) {
            if (shouldStopYtDl) break;
            const url = urls[i];

            logToYtDlConsole(`[${i + 1}/${urls.length}] 正在下載: ${url}`);

            const progressLineEl = document.createElement('div');
            progressLineEl.style.color = 'var(--text-muted)';
            progressLineEl.style.fontSize = '0.85rem';
            progressLineEl.style.paddingLeft = '1rem';
            progressLineEl.textContent = '    └─ 正在獲取媒體串流...';
            if (ytDlConsoleOutput) {
                ytDlConsoleOutput.appendChild(progressLineEl);
                ytDlConsoleOutput.scrollTop = ytDlConsoleOutput.scrollHeight;
            }

            const queryParams = new URLSearchParams({
                url,
                quality: quality || 'best',
                output_dir: outputDir || '',
                cookies_browser: cookiesBrowser || 'brave',
            }).toString();

            const res = await openSseTask(`/api/media/download-stream?${queryParams}`, (percent, msg) => {
                const overallPct = Math.round(((i + (percent / 100)) / urls.length) * 100);
                if (ytDlOverallProgressBar) ytDlOverallProgressBar.style.width = `${overallPct}%`;
                if (ytDlStatProgress) ytDlStatProgress.textContent = `下載中 (${i + 1} / ${urls.length}) - ${percent}%`;
                if (msg) {
                    progressLineEl.textContent = `    └─ ${msg}`;
                    if (ytDlConsoleOutput) ytDlConsoleOutput.scrollTop = ytDlConsoleOutput.scrollHeight;
                }
            });

            if (res.success) {
                successCount++;
                if (ytDlStatSuccess) ytDlStatSuccess.textContent = successCount;
                progressLineEl.style.color = 'var(--status-success)';
                const sizeMb = (res.size / (1024 * 1024)).toFixed(2);
                progressLineEl.textContent = `    └─ ✅ 下載成功: ${res.filename} (${sizeMb} MB)`;
                logToYtDlConsole(`       儲存檔案路徑: ${res.path}`);
                showCompletedFileCard(res.filename, res.path, res.size);
            } else {
                failedCount++;
                if (ytDlStatFailed) ytDlStatFailed.textContent = failedCount;
                progressLineEl.style.color = 'var(--brand-primary)';
                progressLineEl.textContent = `    └─ ❌ 下載失敗: ${res.error}`;
            }

            const currentDonePct = Math.round(((i + 1) / urls.length) * 100);
            if (ytDlOverallProgressBar) ytDlOverallProgressBar.style.width = `${currentDonePct}%`;
        }

        setTaskButtonsRunning(false);
        if (shouldStopYtDl) {
            if (ytDlStatProgress) ytDlStatProgress.textContent = '已手動停止';
            logToYtDlConsole('[系統] ⏹️ 任務已手動停止。');
        } else {
            if (ytDlStatProgress) ytDlStatProgress.textContent = '下載結束';
            if (ytDlOverallProgressBar) ytDlOverallProgressBar.style.width = '100%';
            logToYtDlConsole(`[系統] 🎉 下載結束！成功: ${successCount}，失敗: ${failedCount}`);
            alert(`影音下載結束！\n總數：${urls.length}\n成功：${successCount}\n失敗：${failedCount}`);
        }
    }

    if (btnYtDlStart) {
        btnYtDlStart.addEventListener('click', startYtDownload);
    }

    if (btnYtDlStop) {
        btnYtDlStop.addEventListener('click', () => {
            shouldStopYtDl = true;
            if (activeEventSource) {
                activeEventSource.close();
                activeEventSource = null;
            }
            logToYtDlConsole('[系統] ⚠️ 正在停止目前任務...');
            btnYtDlStop.disabled = true;
        });
    }
});
