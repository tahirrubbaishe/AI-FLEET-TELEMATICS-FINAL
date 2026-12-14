(function () {
  function readSavedTheme() {
    try {
      var v = localStorage.getItem('tm_theme') || localStorage.getItem('fleet_theme');
      if (v === 'light' || v === 'dark') return v;
    } catch (_) {}
    return 'light';
  }

  function applyTheme(mode, persist) {
    var next = mode === 'dark' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-login-theme', next);
    document.documentElement.setAttribute('data-theme', next);
    document.body.setAttribute('data-theme', next);
    document.body.classList.toggle('dark-mode', next === 'dark');
    document.body.classList.toggle('light-mode', next === 'light');

    if (persist) {
      try {
        localStorage.setItem('tm_theme', next);
        localStorage.setItem('fleet_theme', next);
        localStorage.setItem('ai-telematics-theme', next);
      } catch (_) {}
    }

    document.querySelectorAll('#login-theme-seg button[data-mode]').forEach(function (b) {
      var active = b.getAttribute('data-mode') === next;
      b.classList.toggle('is-active', active);
      b.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
  }

  function mountThemeControls() {
    var bar = document.querySelector('#login-view .card-top-bar');
    if (!bar) return;

    if (!document.getElementById('login-theme-seg')) {
      var seg = document.createElement('div');
      seg.id = 'login-theme-seg';
      seg.className = 'login-theme-seg';
      seg.setAttribute('role', 'group');
      seg.setAttribute('aria-label', 'Theme mode');
      seg.innerHTML =
        '<button type="button" data-mode="dark"><i data-lucide="moon"></i><span>Dark</span></button>' +
        '<button type="button" data-mode="light"><i data-lucide="sun"></i><span>Light</span></button>';
      bar.insertBefore(seg, bar.firstChild);

      seg.addEventListener('click', function (e) {
        var btn = e.target.closest('button[data-mode]');
        if (!btn) return;
        applyTheme(btn.getAttribute('data-mode'), true);
      });
    }

    var lang = document.getElementById('language-switcher');
    if (lang && lang.parentElement !== bar) {
      bar.appendChild(lang);
    }

    applyTheme(readSavedTheme(), true);
    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons();
    }
    if (window.i18n && typeof window.i18n.applyTranslations === 'function') {
      window.i18n.applyTranslations();
    } else if (typeof window.applyTranslations === 'function') {
      window.applyTranslations();
    }
  }

  function mountLoginLottie() {
    var el = document.getElementById('login-fleet-lottie');
    if (!el) return;
    el.innerHTML = '<i data-lucide="navigation"></i>';
  }

  function init() {
    mountLoginLottie();
    mountThemeControls();
  }

  window.addEventListener('pageshow', function () {
    applyTheme(readSavedTheme(), false);
  });

  window.addEventListener('storage', function (e) {
    if (e.key === 'tm_theme' || e.key === 'fleet_theme') {
      applyTheme(readSavedTheme(), false);
    }
  });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();

(function () {
  function mountHeroDetails() {
    var screen = document.querySelector('#login-view .login-screen');
    if (!screen || document.querySelector('#login-view .login-globe-decor')) return;

    var topTag = document.createElement('div');
    topTag.className = 'login-tagline-top';
    topTag.innerHTML = '<i data-lucide="shield-check"></i><span data-i18n="login_tagline_top">Smart Fleet. Safer Roads.</span>';

    var bottomTag = document.createElement('div');
    bottomTag.className = 'login-tagline-bottom';
    bottomTag.innerHTML = '<span data-i18n="login_tagline_bottom">Every mile, made lighter.</span>';

    var decor = document.createElement('div');
    decor.className = 'login-globe-decor';
    decor.setAttribute('aria-hidden', 'true');
    decor.innerHTML =
      '<span class="globe-pin pin-1"><i data-lucide="map-pin"></i></span>' +
      '<span class="globe-pin pin-2"><i data-lucide="map-pin"></i></span>' +
      '<span class="globe-pin pin-3"><i data-lucide="map-pin"></i></span>' +
      '<div class="globe-callout">' +
        '<span class="globe-callout-ico"><i data-lucide="radar"></i></span>' +
        '<div>' +
          '<div class="globe-callout-title" data-i18n="login_callout_title">Live Telemetry</div>' +
          '<div class="globe-callout-sub" data-i18n="login_callout_sub">GPS · Fuel · Alerts</div>' +
        '</div>' +
      '</div>';

    screen.appendChild(topTag);
    screen.appendChild(bottomTag);
    screen.appendChild(decor);

    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons();
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mountHeroDetails);
  } else {
    mountHeroDetails();
  }
})();

(function () {
  function openRegisterIfRequested() {
    var params = new URLSearchParams(window.location.search);
    if (params.get('register') !== '1') return;
    var nameGroup = document.getElementById('name-group');
    var toggle = document.getElementById('toggle-auth');
    if (!toggle) return;
    var hidden = !nameGroup || window.getComputedStyle(nameGroup).display === 'none';
    if (hidden) toggle.click();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      setTimeout(openRegisterIfRequested, 0);
    });
  } else {
    setTimeout(openRegisterIfRequested, 0);
  }
})();
