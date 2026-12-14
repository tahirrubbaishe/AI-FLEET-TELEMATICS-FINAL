(function() {
    const LANGUAGES = [
        { code: "en", native: "English", english: "English" },
        { code: "ar", native: "العربية", english: "Arabic" },
        { code: "de", native: "Deutsch", english: "German" },
        { code: "es", native: "Español", english: "Spanish" },
        { code: "fr", native: "Français", english: "French" },
        { code: "hi", native: "हिन्दी", english: "Hindi" },
        { code: "id", native: "Bahasa Indonesia", english: "Indonesian" },
        { code: "tr", native: "Türkçe", english: "Turkish" },
        { code: "ur", native: "اردو", english: "Urdu" },
        { code: "zh", native: "简体中文", english: "Chinese (Simplified)" }
    ];

    window.renderLanguageSwitcher = function(containerId) {
        const container = document.getElementById(containerId);
        if (!container) return;

        container.innerHTML = '';

        const select = document.createElement('select');
        select.id = 'fleet-language-select';
        select.style.cssText = `
            font-size: 13px;
            padding: 6px 10px;
            border-radius: 6px;
            border: 1px solid var(--ds-border, #cbd5e1);
            background: var(--ds-surface, #ffffff);
            color: var(--ds-text, #1e293b);
            cursor: pointer;
            min-width: 180px;
            outline: none;
        `;

        LANGUAGES.forEach(lang => {
            const option = document.createElement('option');
            option.value = lang.code;
            if (lang.native !== lang.english) {
                option.textContent = `${lang.native} (${lang.english})`;
            } else {
                option.textContent = lang.native;
            }
            if (typeof getLanguage === 'function' && getLanguage() === lang.code) {
                option.selected = true;
            }
            select.appendChild(option);
        });

        select.addEventListener('change', (e) => {
            if (typeof setLanguage === 'function') {
                setLanguage(e.target.value);
            }
        });

        document.addEventListener('languageChanged', (e) => {
            if (e.detail && e.detail.code) {
                select.value = e.detail.code;
            }
        });

        container.appendChild(select);
    };
})();
