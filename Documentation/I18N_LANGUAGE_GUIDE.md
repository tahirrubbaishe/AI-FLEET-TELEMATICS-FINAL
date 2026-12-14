# Fleet AI & Telematics — Multi-Language (i18n) & RTL Documentation
**Updated:** November 30, 2026 | **Supported Languages:** 10 (`en`, `ur`, `ar`, `de`, `es`, `fr`, `hi`, `id`, `tr`, `zh`)

---

## 1. Architecture Overview
The multi-language system is 100% client-side, fast, and JSON-driven with zero page reloads required:
- **`static/js/i18n.js`** — Core translation engine (`window.setLanguage`, `window.t`, `applyTranslations`), font loader, RTL layout handler, and debounced dynamic table translator.
- **`static/js/language-switcher.js`** — Renders the language selector dropdown (`#language-switcher`) on the login screen and saves the active locale in `localStorage.getItem('fleet_language')`.
- **`static/i18n/languages.json`** — Metadata registry listing language codes, native names, and text direction (`ltr` vs. `rtl`).
- **`static/i18n/<code>.json`** — Key-value translation dictionaries for all 10 supported languages (`en.json`, `ur.json`, `ar.json`, `de.json`, `es.json`, `fr.json`, `hi.json`, `id.json`, `tr.json`, `zh.json`).

---

## 2. Supported Languages & Directionality

| Code | Language | Native Name | Direction | Web Font Loaded |
| :--- | :--- | :--- | :--- | :--- |
| `en` | English (Default) | English | `ltr` | Default UI Font |
| `ur` | Urdu | اردو | `rtl` | Noto Nastaliq Urdu |
| `ar` | Arabic | العربية | `rtl` | Noto Naskh Arabic |
| `de` | German | Deutsch | `ltr` | Default UI Font |
| `es` | Spanish | Español | `ltr` | Default UI Font |
| `fr` | French | Français | `ltr` | Default UI Font |
| `hi` | Hindi | हिन्दी | `ltr` | Noto Sans Devanagari |
| `id` | Indonesian | Bahasa Indonesia | `ltr` | Default UI Font |
| `tr` | Turkish | Türkçe | `ltr` | Default UI Font |
| `zh` | Chinese (Simplified) | 简体中文 | `ltr` | Noto Sans SC |

---

## 3. What RTL Polish Does (Urdu & Arabic)
When `ur` or `ar` is selected:
1. **`document.documentElement.dir = "rtl"`** flips the document flow from right to left.
2. **Sidebar & Main Area Mirroring:** `.sidebar` anchors to `right: 0` (`left: auto`), and `.main-content` / `.main-area` shifts `margin-right` to match the sidebar width.
3. **Typography & Line Height:** Loads `Noto Nastaliq Urdu` / `Noto Naskh Arabic` and applies `line-height: 1.9` on `.locale-ur .nav-item` so tall Urdu characters never clip vertically.

---

## 4. How to Add New Translations
1. **Static HTML Elements:** Add `data-i18n="your_key"` (or `data-i18n-placeholder="your_key"` for inputs) in `static/index.html`.
2. **Locale JSON Files:** Add `"your_key": "Translated Text"` to `static/i18n/en.json` and all other `static/i18n/*.json` files. If a key is missing in another language, `window.t(key)` safely falls back to `en.json`.
3. **Dynamic JS Strings:** Call `window.t('your_key')` inside JS renderers or listen to `document.addEventListener('languageChanged', callback)`.
