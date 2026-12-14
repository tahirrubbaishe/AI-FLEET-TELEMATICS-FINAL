// ==========================================
// 1. GLOBAL VARIABLES & CONFIG
// ==========================================
let authToken = localStorage.getItem('fleet_token');
let userRole = localStorage.getItem('fleet_role');
let userName = localStorage.getItem('fleet_name');

let latestVehicles = [];
let alertPreferences = {};
let map = null;
let markers = {};

let currentSessionId = localStorage.getItem('fleet_session_id') || ('session-' + Math.random().toString(36).substr(2, 9));
localStorage.setItem('fleet_session_id', currentSessionId);

const TRACCAR_EVENT_TYPES = [
    { id: 'deviceOnline', label: 'Device Online', category: 'General' },
    { id: 'deviceOffline', label: 'Device Offline', category: 'General' },
    { id: 'deviceMoving', label: 'Device Moving', category: 'General' },
    { id: 'deviceStopped', label: 'Device Stopped', category: 'General' },
    { id: 'ignitionOn', label: 'Ignition ON', category: 'General' },
    { id: 'ignitionOff', label: 'Ignition OFF', category: 'General' },
    { id: 'sos', label: 'SOS / Panic', category: 'Emergency' },
    { id: 'accident', label: 'Accident Detected', category: 'Emergency' },
    { id: 'deviceOverspeed', label: 'Overspeed', category: 'Safety' },
    { id: 'hardAcceleration', label: 'Hard Acceleration', category: 'Safety' },
    { id: 'hardBraking', label: 'Hard Braking', category: 'Safety' },
    { id: 'hardCornering', label: 'Hard Cornering', category: 'Safety' },
    { id: 'fatigueDriving', label: 'Fatigue Driving', category: 'Safety' },
    { id: 'geofenceEnter', label: 'Geofence Enter', category: 'Security' },
    { id: 'geofenceExit', label: 'Geofence Exit', category: 'Security' },
    { id: 'powerCut', label: 'Power Cut', category: 'Security' },
    { id: 'jamming', label: 'GPS Jamming', category: 'Security' },
    { id: 'tampering', label: 'Device Tampering', category: 'Security' },
    { id: 'lowBattery', label: 'Low Battery', category: 'Status' },
    { id: 'fault', label: 'Engine Fault', category: 'Maintenance' }
];

// ==========================================
// 2. UTILITY FUNCTIONS
// ==========================================
function safeCreateIcons() {
    try { if (typeof lucide !== 'undefined') lucide.createIcons(); } catch (e) { }
}

function authHeaders() { 
    return { 'Authorization': `Bearer ${authToken}`, 'Content-Type': 'application/json' }; 
}

function handlePortalSessionExpired(response) {
    if (!response || response.status !== 401) return false;
    authToken = null;
    localStorage.removeItem('fleet_token');
    checkAuthState();
    return true;
}

function showNotification(msg, type) {
    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;
    toast.innerHTML = `
        <div class="toast-content" style="position:fixed; bottom:40px; left:50%; transform:translateX(-50%); background:rgba(10, 15, 30, 0.95); backdrop-filter:blur(10px); padding:16px 24px; border-radius:16px; border:1px solid var(--border-strong); z-index:9999; display:flex; align-items:center; gap:12px; color:#fff; font-weight:600; box-shadow:0 20px 50px rgba(0,0,0,0.5);">
            <i data-lucide="${type === 'success' ? 'check-circle' : 'alert-triangle'}" style="color:${type === 'success' ? 'var(--brand-success)' : 'var(--brand-danger)'}"></i>
            <span>${msg}</span>
        </div>
    `;
    document.body.appendChild(toast);
    safeCreateIcons();
    setTimeout(() => {
        toast.style.transition = '0.5s opacity';
        toast.style.opacity = '0';
        setTimeout(() => toast.remove(), 500);
    }, 4000);
}

function formatVehicleDisplayName(v) {
    if (!v) return 'Unknown Asset';
    const imei = String(v.uniqueId || v.uniqueid || '');
    const last6 = imei.length >= 6 ? imei.slice(-6) : imei;
    const rawName = (v.name || '').trim();
    if (!rawName || rawName.toLowerCase() === 'unknown' || rawName === imei) {
        return `vehicle-${last6}`;
    }
    if (rawName.toLowerCase().endsWith(`-${last6}`)) return rawName;
    return `${rawName}-${last6}`;
}

function formatDriverDisplayName(v) {
    if (!v) return 'No Driver';
    const imei = String(v.uniqueId || v.uniqueid || '');
    const last6 = imei.length >= 6 ? imei.slice(-6) : imei;
    return `driver-${last6}`;
}

function getVehicleStatus(v) {
    if (v.attributes?.alarm || (v.attributes?.motion === false && v.attributes?.ignition === true)) {
        return { label: 'Alert active', color: '#f59e0b', class: 'alert' };
    }
    if (!v.lastUpdate) return { label: 'Offline', color: '#ef4444', class: 'offline' };
    
    const diffMinutes = (new Date() - new Date(v.lastUpdate)) / (1000 * 60);
    if (diffMinutes > 10) return { label: 'Offline', color: '#ef4444', class: 'offline' };

    const ignition = v.attributes?.ignition === true || (v.attributes?.ignition === undefined && v.speed > 2);
    if (v.speed > 2) return { label: 'Moving', color: '#22c55e', class: 'moving' };
    else if (ignition) return { label: 'Idle', color: '#eab308', class: 'idle' };
    else return { label: 'Online', color: '#3b82f6', class: 'online' };
}

// ==========================================
// 3. THEME & UI LOGIC
// ==========================================
function applySavedTheme() {
    const theme = localStorage.getItem('tm_theme') || localStorage.getItem('fleet_theme') || 'light';
    const shouldUseLight = theme === 'light';
    document.body.classList.toggle('light-theme', shouldUseLight);
    document.body.setAttribute('data-theme', shouldUseLight ? 'light' : 'dark');
    
    const icon = document.querySelector('#global-theme-toggle i');
    if (icon) icon.setAttribute('data-lucide', shouldUseLight ? 'moon' : 'sun');
    
    localStorage.setItem('fleet_theme', shouldUseLight ? 'light' : 'dark');
    localStorage.setItem('tm_theme', shouldUseLight ? 'light' : 'dark');
    safeCreateIcons();
}

// ==========================================
// 4. NAVIGATION & VIEW SWITCHING
// ==========================================
function switchView(view) {
    if (!view) return;
    
    document.querySelectorAll('.nav-item').forEach(i => {
        i.classList.remove('active');
        if (i.getAttribute('data-view') === view) i.classList.add('active');
    });

    document.querySelectorAll('.sub-view').forEach(v => {
        v.classList.remove('active-view');
        v.classList.add('hidden-view');
        if (v.id === `view-${view}`) {
            v.classList.remove('hidden-view');
            v.classList.add('active-view');
        }
    });

    // View-specific Init logic
    if (view === 'analytics' && typeof loadDashboardData === 'function') loadDashboardData();
    if (view === 'map' && typeof initMap === 'function') initMap();
    if (view === 'vehicle-intel' && typeof loadVehicleList === 'function') loadVehicleList(); // <-- YEH LINE ADD KI HAI
    if (view === 'driver' && typeof initDriverView === 'function') initDriverView();
    if (view === 'drivers' && typeof initDriversView === 'function') initDriversView();
    if (view === 'jobs' && typeof initJobsView === 'function') initJobsView();
    if (view === 'fuel' && typeof initFuelAnalytics === 'function') initFuelAnalytics();
    if (view === 'maintenance' && typeof initMaintenanceCenter === 'function') initMaintenanceCenter();
    if (view === 'workshop' && typeof initWorkshop === 'function') initWorkshop();
    if (view === 'trips' && typeof initTripsView === 'function') {
    initTripsView();
}
    if (view === 'planner' && typeof initPlanner === 'function') initPlanner();
    if (view === 'inspections' && typeof initInspections === 'function') initInspections();
    if (view === 'data-import' && typeof initDataImportView === 'function') initDataImportView();
    if (view === 'settings' && typeof initSettingsView === 'function') initSettingsView();
    if (view === 'user-guide' && typeof initUserGuideView === 'function') initUserGuideView();
    if (view === 'project-timeline') {
        setTimeout(() => { if (typeof loadFullProjectTimeline === 'function') loadFullProjectTimeline(); }, 100);
    }
}
window.switchView = switchView;

// ==========================================
// 5. AUTHENTICATION LOGIC (Login/Logout)
// ==========================================
let loginView, appView, loginForm, loginError, logoutBtn, userNameDisplay, roleDisplay, roleText;

function initAuthElements() {
    loginView = document.getElementById('login-view');
    appView = document.getElementById('app-view');
    loginForm = document.getElementById('login-form');
    loginError = document.getElementById('login-error');
    logoutBtn = document.getElementById('logout-btn');
    userNameDisplay = document.getElementById('user-name-display');
    roleDisplay = document.getElementById('role-display');
    roleText = document.getElementById('role-text');
}

function checkAuthState() {
    if (!loginView || !appView) initAuthElements();
    if (!loginView || !appView) return;

    if (authToken) {
        loginView.classList.replace('active-view', 'hidden-view');
        loginView.classList.add('hidden-view');
        appView.classList.replace('hidden-view', 'active-view');
        appView.classList.add('active-view');
        
        if (roleText) roleText.innerText = userRole || 'USER';
        if (roleDisplay) roleDisplay.style.color = (userRole === 'SUPERADMIN' || userRole === 'ADMIN') ? 'var(--brand-success)' : 'var(--brand-primary)';
        if (userNameDisplay) userNameDisplay.innerText = userName || 'Operator';
        
        if (typeof loadDashboardData === 'function') loadDashboardData();
        if (typeof loadChatHistory === 'function') loadChatHistory();
    } else {
        appView.classList.replace('active-view', 'hidden-view');
        appView.classList.add('hidden-view');
        loginView.classList.replace('hidden-view', 'active-view');
        loginView.classList.add('active-view');
    }
}
window.checkAuthState = checkAuthState;

// ==========================================
// 6. INITIALIZATION
// ==========================================
document.addEventListener('DOMContentLoaded', () => {
    initAuthElements();
    applySavedTheme();
    checkAuthState();
    safeCreateIcons();

    // Pre-fill Remembered Email
    const savedEmail = localStorage.getItem('fleet_remember_email');
    if (savedEmail) {
        const emailInput = document.getElementById('email');
        const rememberCheckbox = document.getElementById('remember-me');
        if (emailInput) emailInput.value = savedEmail;
        if (rememberCheckbox) rememberCheckbox.checked = true;
    }

    // Login/Register Form Submit
    if (loginForm) {
        loginForm.addEventListener('submit', async (e) => {
            e.preventDefault();
            const email = document.getElementById('email')?.value.trim();
            const password = document.getElementById('password')?.value.trim();
            const nameField = document.getElementById('name');
            const nameGroup = document.getElementById('name-group');
            const btn = loginForm.querySelector('.auth-btn');
            
            if (!email || !password) {
                if (loginError) loginError.innerText = 'Please enter both email and security key.';
                return;
            }

            // Check if we are in registration mode (Name field is visible)
            const isRegister = nameGroup && (nameGroup.style.display === 'block' || window.getComputedStyle(nameGroup).display === 'block');
            
            const endpoint = isRegister ? '/api/v1/auth/register' : '/api/auth/login';

            let body, headers = {};

            if (isRegister) {
                headers['Content-Type'] = 'application/json';
                body = JSON.stringify({
                    email: email,
                    password: password,
                    name: nameField?.value.trim() || 'New User',
                    device_uniqueid: "temp_device_" + Date.now()
                });
            } else {
                headers['Content-Type'] = 'application/x-www-form-urlencoded';
                body = `username=${encodeURIComponent(email)}&password=${encodeURIComponent(password)}`;
            }

            if (btn) btn.innerHTML = `<span>${isRegister ? 'Creating Account...' : 'Signing In...'}</span> <i data-lucide="loader-2" class="spin"></i>`;
            safeCreateIcons();
            if (loginError) loginError.innerText = '';

            try {
                const response = await fetch(endpoint, { method: 'POST', headers: headers, body: body });
                
                let data;
                try {
                    data = await response.json();
                } catch (jsonErr) {
                    throw new Error('Server returned an invalid response. Check backend logs.');
                }
                
                if (response.ok) {
                    authToken = data.access_token;
                    userRole = data.role || 'ADMIN'; 
                    userName = data.name || (isRegister ? nameField.value : 'Operator');
                    
                    localStorage.setItem('fleet_token', authToken);
                    localStorage.setItem('fleet_role', userRole);
                    localStorage.setItem('fleet_name', userName);

                    const rememberMe = document.getElementById('remember-me')?.checked;
                    if (rememberMe) {
                        localStorage.setItem('fleet_remember_email', email);
                    } else {
                        localStorage.removeItem('fleet_remember_email');
                    }

                    checkAuthState();
                } else {
                    if (response.status === 422) {
                        let errMsg = 'Invalid input format.';
                        if (data.detail && Array.isArray(data.detail) && data.detail.length > 0) {
                            errMsg = `Validation Error: ${data.detail[0].loc.join('.')} - ${data.detail[0].msg}`;
                        }
                        if (loginError) loginError.innerText = errMsg;
                    } else if (response.status === 409 || (data.detail && data.detail.toLowerCase().includes('already registered'))) {
                        if (loginError) {
                            loginError.innerHTML = `Email already registered. <a href="#" onclick="event.preventDefault(); document.getElementById('toggle-auth').click();" style="color:var(--brand-primary); text-decoration:underline; font-weight:700; margin-left:5px;">Sign In here</a>`;
                        }
                    } else if (response.status === 401) {
                        if (loginError) loginError.innerText = 'Invalid email or password.';
                    } else {
                        if (loginError) loginError.innerText = data.detail || 'Authentication failed.';
                    }
                }
            } catch (err) {
                if (loginError) loginError.innerText = err.message || 'Server connection error.';
            } finally {
                if (btn) btn.innerHTML = `<span>${isRegister ? 'Create Account' : 'Access System'}</span> <i data-lucide="arrow-right" class="btn-icon"></i>`;
                safeCreateIcons();
            }
        });
    }

    // Toggle Between Login & Registration (Request Access)
    function toggleAuthMode(e) {
        if (e) e.preventDefault();
        const nmGroup = document.getElementById('name-group');
        const authBtnSpan = document.querySelector('.auth-btn span');
        const toggText = document.getElementById('toggle-text');
        const lTitle = document.querySelector('.login-title');
        const lSubtitle = document.querySelector('.login-subtitle');

        if (!nmGroup) return;

        const isLog = nmGroup.style.display === 'none' || window.getComputedStyle(nmGroup).display === 'none';
        if (isLog) {
            nmGroup.style.display = 'block';
            if (authBtnSpan) authBtnSpan.innerText = 'Create Account';
            if (toggText) toggText.innerHTML = 'Already have access? <a href="#" id="toggle-auth" class="auth-link">Sign In</a>';
            if (lTitle) lTitle.innerText = 'Join AI - Telematics';
            if (lSubtitle) lSubtitle.innerText = 'Create your enterprise fleet account';
        } else {
            nmGroup.style.display = 'none';
            if (authBtnSpan) authBtnSpan.innerText = 'Access System';
            if (toggText) toggText.innerHTML = 'New to Telematics? <a href="#" id="toggle-auth" class="auth-link" data-i18n="req_access">Request Access</a>';
            if (lTitle) lTitle.innerText = 'AI - Telematics';
            if (lSubtitle) lSubtitle.innerText = 'AI-powered Fleet Intelligence Platform';
        }

        document.getElementById('toggle-auth')?.addEventListener('click', toggleAuthMode);
        safeCreateIcons();
    }

    document.getElementById('toggle-auth')?.addEventListener('click', toggleAuthMode);

    // Toggle Password Visibility
    const togglePassBtn = document.getElementById('toggle-password-btn');
    const passInput = document.getElementById('password');
    if (togglePassBtn && passInput) {
        togglePassBtn.addEventListener('click', (e) => {
            e.preventDefault();
            const isPassword = passInput.type === 'password';
            passInput.type = isPassword ? 'text' : 'password';
            const icon = togglePassBtn.querySelector('i, svg');
            if (icon) icon.setAttribute('data-lucide', isPassword ? 'eye-off' : 'eye');
            safeCreateIcons();
        });
    }

    // Sidebar Toggle
    document.getElementById('toggle-sidebar')?.addEventListener('click', () => {
        const sidebar = document.getElementById('sidebar');
        if (sidebar) {
            sidebar.classList.toggle('minimized');
            localStorage.setItem('fleet_sidebar_minimized', sidebar.classList.contains('minimized'));
            setTimeout(() => { if (map) map.invalidateSize(); }, 350);
        }
    });

    // Global Theme Toggle
    document.getElementById('global-theme-toggle')?.addEventListener('click', () => {
        document.body.classList.toggle('light-theme');
        const isLight = document.body.classList.contains('light-theme');
        document.body.setAttribute('data-theme', isLight ? 'light' : 'dark');
        localStorage.setItem('fleet_theme', isLight ? 'light' : 'dark');
        localStorage.setItem('tm_theme', isLight ? 'light' : 'dark');
        
        const icon = document.querySelector('#global-theme-toggle i');
        if (icon) {
            icon.setAttribute('data-lucide', isLight ? 'moon' : 'sun');
            safeCreateIcons();
        }
    });

    // Nav Items Click
    document.querySelectorAll('.nav-item').forEach(item => {
        item.addEventListener('click', (e) => {
            e.preventDefault();
            switchView(item.getAttribute('data-view'));
        });
    });

    // Logout
    document.getElementById('logout-btn')?.addEventListener('click', () => { 
        localStorage.clear(); 
        location.reload(); 
    });
});