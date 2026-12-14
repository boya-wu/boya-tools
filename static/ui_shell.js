// =========================================================================
// App-Shell UI Controller (Topbar sync, Dark/Light Theme, Mobile Drawer)
// =========================================================================
document.addEventListener('DOMContentLoaded', () => {
    const TAB_META = {
        'tab-youtube': {
            title: '影片搜尋與下載',
            desc: '搜尋頻道與播放清單，多執行緒偵測字幕並批次下載 MP3 / MP4',
        },
        'tab-yt-download': {
            title: '影音與字幕下載 (YT / B站)',
            desc: '支援 YouTube 與 Bilibili 直抓字幕，無字幕自動轉 MP3 並交由 Google Gemini AI 生成逐字稿',
        },
        'tab-batch': {
            title: '智慧批次自動搜尋',
            desc: '依關鍵字批次搜尋 YouTube 字幕網址、無字幕音訊與相關 PDF 書籍',
        },
        'tab-twitter': {
            title: 'Twitter/X 影片下載',
            desc: '單一或批次貼上推文網址，快速擷取最高畫質 MP4 影片',
        },
        'tab-word2md': {
            title: 'Word 轉 Markdown',
            desc: '遞迴掃描本機資料夾內的 .docx 檔案，自動備份並轉換為乾淨 Markdown',
        },
        'tab-pdf': {
            title: 'PDF 書籍搜尋與下載',
            desc: '搜尋公開 PDF 電子書並驗證頁數與有效檔案格式，支援一鍵批次儲存',
        },
        'tab-transcode-ai-audio': {
            title: 'AI 逐字稿音訊轉檔',
            desc: '最佳化 16kHz 單聲道音訊，大幅縮小體積以加速雲端 / 本機語音辨識',
        },
        'tab-extract-audio': {
            title: 'MP4 音訊萃取',
            desc: '從影片無損萃取音軌或依 API 體積上限自動壓縮為 MP3 / WAV',
        },
        'tab-compress-video': {
            title: 'MP4 視訊壓縮',
            desc: '針對 AI 視覺分析或日常保存壓縮影片，嚴格控制檔案於 200MB 以內',
        },
        'tab-compress-image': {
            title: '圖片批次壓縮',
            desc: '遞迴縮放長邊像素並轉換格式，適合 AI 模型辨識前處理與空間瘦身',
        },
    };

    const topbarTitle = document.getElementById('topbar-tool-title');
    const topbarDesc = document.getElementById('topbar-tool-desc');
    const appSidebar = document.getElementById('app-sidebar');
    const sidebarBackdrop = document.getElementById('sidebar-backdrop');
    const btnMobileMenu = document.getElementById('btn-mobile-menu');
    const btnThemeToggle = document.getElementById('btn-theme-toggle');
    const themeToggleLabel = document.getElementById('theme-toggle-label');
    const tabButtons = document.querySelectorAll('.tab-button');

    function syncTopbarFromActiveTab() {
        const activeBtn = document.querySelector('.tab-button.active');
        if (!activeBtn) return;
        const meta = TAB_META[activeBtn.id];
        if (meta) {
            if (topbarTitle) topbarTitle.textContent = meta.title;
            if (topbarDesc) topbarDesc.textContent = meta.desc;
        }
    }

    function closeMobileSidebar() {
        if (appSidebar) appSidebar.classList.remove('open');
        if (sidebarBackdrop) sidebarBackdrop.classList.remove('show');
    }

    function openMobileSidebar() {
        if (appSidebar) appSidebar.classList.add('open');
        if (sidebarBackdrop) sidebarBackdrop.classList.add('show');
    }

    // 同步初始分頁並監聽 tab-button class 變化（包含程式切換 setTabActive）
    syncTopbarFromActiveTab();
    const tabObserver = new MutationObserver(() => syncTopbarFromActiveTab());
    tabButtons.forEach((btn) => {
        tabObserver.observe(btn, { attributes: true, attributeFilter: ['class'] });
        btn.addEventListener('click', () => {
            syncTopbarFromActiveTab();
            closeMobileSidebar();
        });
    });

    if (btnMobileMenu) {
        btnMobileMenu.addEventListener('click', () => {
            if (appSidebar && appSidebar.classList.contains('open')) {
                closeMobileSidebar();
            } else {
                openMobileSidebar();
            }
        });
    }

    if (sidebarBackdrop) {
        sidebarBackdrop.addEventListener('click', closeMobileSidebar);
    }

    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            closeMobileSidebar();
        }
    });

    // 深淺色模式切換與 UI 同步
    function updateThemeButton(isDark) {
        if (!btnThemeToggle) return;
        const iconEl = btnThemeToggle.querySelector('svg, i');
        if (iconEl) {
            iconEl.setAttribute('data-lucide', isDark ? 'sun' : 'moon');
        }
        if (themeToggleLabel) {
            themeToggleLabel.textContent = isDark ? '淺色模式' : '深色模式';
        }
        if (window.lucide) window.lucide.createIcons();
    }

    const initialDark = document.documentElement.getAttribute('data-theme') === 'dark';
    updateThemeButton(initialDark);

    if (btnThemeToggle) {
        btnThemeToggle.addEventListener('click', () => {
            const nowDark = document.documentElement.getAttribute('data-theme') !== 'dark';
            if (nowDark) {
                document.documentElement.setAttribute('data-theme', 'dark');
                localStorage.setItem('boya-theme', 'dark');
            } else {
                document.documentElement.removeAttribute('data-theme');
                localStorage.setItem('boya-theme', 'light');
            }
            updateThemeButton(nowDark);
        });
    }
});
