(function() {
    let currentLang = localStorage.getItem('fleet_language') || 'en';
    let languagesMeta = {};
    let translations = {};
    let fallbackTranslations = {};
    const translationCache = {};

    const FONT_CONFIGS = {
        ur: { family: 'Noto Nastaliq Urdu', url: 'https://fonts.googleapis.com/css2?family=Noto+Nastaliq+Urdu:wght@400;700&display=swap', id: 'font-urdu' },
        ar: { family: 'Noto Naskh Arabic', url: 'https://fonts.googleapis.com/css2?family=Noto+Naskh+Arabic:wght@400;700&display=swap', id: 'font-arabic' },
        hi: { family: 'Noto Sans Devanagari', url: 'https://fonts.googleapis.com/css2?family=Noto+Sans+Devanagari:wght@400;700&display=swap', id: 'font-hindi' },
        zh: { family: 'Noto Sans SC', url: 'https://fonts.googleapis.com/css2?family=Noto+Sans+SC:wght@400;700&display=swap', id: 'font-chinese' }
    };

    function injectRtlStyles() {
        if (document.getElementById('i18n-rtl-style')) return;
        const style = document.createElement('style');
        style.id = 'i18n-rtl-style';
        style.textContent = `
            [dir="rtl"] body { text-align: right; direction: rtl; }
            [dir="rtl"] .nav-item { text-align: right; }
            [dir="rtl"] input, [dir="rtl"] textarea { text-align: right; direction: rtl; }
            [dir="rtl"] .sidebar { left: auto; right: 0; }
            [dir="rtl"] .main-content, [dir="rtl"] .main-area { margin-left: 0 !important; margin-right: var(--sidebar-width, 260px) !important; }
            body.locale-ur .nav-item { line-height: 1.9; font-size: 0.92rem; padding-top: 8px; padding-bottom: 8px; }
        `;
        document.head.appendChild(style);
    }

    function loadFont(code) {
        document.body.className = document.body.className.replace(/\blocale-\S+/g, '').trim();
        document.body.classList.add(`locale-${code}`);

        const config = FONT_CONFIGS[code];
        if (!config) return;

        if (!document.getElementById(config.id)) {
            const link = document.createElement('link');
            link.id = config.id;
            link.rel = 'stylesheet';
            link.href = config.url;
            document.head.appendChild(link);
        }

        if (!document.getElementById('i18n-font-style')) {
            const style = document.createElement('style');
            style.id = 'i18n-font-style';
            document.head.appendChild(style);
        }

        const fontStyle = document.getElementById('i18n-font-style');
        fontStyle.textContent = `
            body.locale-${code} { font-family: "${config.family}", sans-serif !important; }
        `;
    }

    window.getLanguage = function() {
        return currentLang;
    };

    window.t = function(key) {
        if (translations[key] !== undefined && translations[key] !== null) {
            return translations[key];
        }
        if (fallbackTranslations[key] !== undefined && fallbackTranslations[key] !== null) {
            return fallbackTranslations[key];
        }
        return key;
    };

    function applyTranslations() {
        document.documentElement.lang = currentLang;
        const dir = (languagesMeta[currentLang] && languagesMeta[currentLang].dir) || 'ltr';
        document.documentElement.dir = dir;
        loadFont(currentLang);

        document.querySelectorAll('[data-i18n]').forEach(el => {
            const key = el.getAttribute('data-i18n');
            const translated = window.t(key);
            if (translated) {
                el.textContent = translated;
            }
        });

        document.querySelectorAll('[data-i18n-placeholder]').forEach(el => {
            const key = el.getAttribute('data-i18n-placeholder');
            const translated = window.t(key);
            if (translated) {
                el.placeholder = translated;
            }
        });

        document.querySelectorAll('[data-i18n-title]').forEach(el => {
            const key = el.getAttribute('data-i18n-title');
            const translated = window.t(key);
            if (translated) {
                el.title = translated;
            }
        });

        document.dispatchEvent(new CustomEvent('languageChanged', { detail: { code: currentLang } }));
    }

    window.setLanguage = async function(code) {
        if (!languagesMeta[code] && code !== 'en') {
            code = 'en';
        }
        currentLang = code;
        localStorage.setItem('fleet_language', code);

        try {
            if (!translationCache[code]) {
                const res = await fetch(`/static/i18n/${code}.json`);
                if (res.ok) {
                    translationCache[code] = await res.json();
                } else {
                    translationCache[code] = {};
                }
            }
            translations = translationCache[code];
        } catch (e) {
            console.error('Failed to load translations for:', code, e);
            translations = {};
        }

        applyTranslations();
    };

    
    const DYNAMIC_TEXT_MAP = {
        'NAME': 'th_name', 'CATEGORY': 'th_category', 'DEFAULT KM': 'th_default_km', 'DEFAULT DAYS': 'th_default_days',
        'PRIORITY': 'th_priority', 'ENGINE HRS': 'th_engine_hrs', 'UPDATED': 'th_updated', 'STATUS': 'th_status',
        'ACTIONS': 'th_actions', 'JOB ID': 'th_job_id', 'VEHICLE': 'th_vehicle', 'DRIVER': 'th_driver',
        'WORKSHOP': 'th_workshop', 'IN STATUS': 'th_in_status', 'COST (PKR)': 'th_cost_pkr', 'PART': 'th_part',
        'IN STOCK': 'th_in_stock', 'MIN': 'th_min', 'UNIT PRICE': 'th_unit_price', 'STOCK VALUE': 'th_stock_value',
        'SUPPLIER': 'th_supplier', 'Active': 'opt_active', 'Inactive': 'opt_inactive', 'Pending': 'st_pending',
        'Completed': 'st_completed', 'In Progress': 'st_in_progress', 'low': 'pri_low', 'medium': 'pri_medium',
        'high': 'pri_high', 'critical': 'pri_critical', 'View Details': 'btn_view_details', 'Edit': 'btn_edit', 'Deactivate': 'btn_deactivate'
    };
    let _tblTimer = null;
    let _isTranslating = false;
    function translateDynamicTables() {
        if (!currentLang || currentLang === 'en' || _isTranslating) return;
        _isTranslating = true;
        try {
            document.querySelectorAll('table th, table td span, table td button, select option').forEach(el => {
                if (el.children.length > 0) return;
                const raw = (el.dataset.origText || el.textContent).trim();
                if (!el.dataset.origText && raw) el.dataset.origText = raw;
                const clean = raw.replace(/[▲▼↕]/g, '').trim();
                const key = DYNAMIC_TEXT_MAP[clean];
                if (key) {
                    const tr = window.t(key);
                    const nextVal = raw.includes('▲') ? tr + ' ▲' : (raw.includes('▼') ? tr + ' ▼' : tr);
                    if (tr && tr !== key && el.textContent !== nextVal) el.textContent = nextVal;
                }
            });
        } finally {
            _isTranslating = false;
        }
    }
    const syncTblObs = () => { tblObs.disconnect(); if (currentLang !== 'en' && document.body) tblObs.observe(document.body, { childList: true, subtree: true }); };
    document.addEventListener('languageChanged', () => { syncTblObs(); setTimeout(translateDynamicTables, 120); });
    const tblObs = new MutationObserver(() => {
        if (_isTranslating || currentLang === 'en') return;
        clearTimeout(_tblTimer);
        _tblTimer = setTimeout(translateDynamicTables, 250);
    });
    document.addEventListener('DOMContentLoaded', syncTblObs);

    async function initI18n() {
        injectRtlStyles();
        try {
            const metaRes = await fetch('/static/i18n/languages.json');
            if (metaRes.ok) {
                languagesMeta = await metaRes.json();
            }
        } catch (e) {
            console.error('Failed to load languages.json', e);
            languagesMeta = { en: { native: "English", english: "English", dir: "ltr" } };
        }

        if (!languagesMeta[currentLang]) {
            currentLang = 'en';
        }

        try {
            const enRes = await fetch('/static/i18n/en.json');
            if (enRes.ok) {
                fallbackTranslations = await enRes.json();
                translationCache['en'] = fallbackTranslations;
            }
        } catch (e) {
            console.error('Failed to load en.json fallback', e);
        }

        await window.setLanguage(currentLang);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initI18n);
    } else {
        initI18n();
    }
})();
