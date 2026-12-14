// ==========================================
// PLANNER & RULES MODULE (planner.js)
// ==========================================

function initPlanner() {
    const tc = document.getElementById('planner-tab-content');
    if (tc) {
        tc.innerHTML = `
            <div class="premium-card" style="padding:60px 20px; text-align:center; color:var(--text-dim); display:flex; flex-direction:column; align-items:center; justify-content:center;">
                <div style="width:64px; height:64px; border-radius:16px; background:rgba(99,102,241,0.1); color:#6366f1; display:flex; align-items:center; justify-content:center; margin-bottom:16px;">
                    <i data-lucide="settings-2" style="width:32px; height:32px;"></i>
                </div>
                <h3 style="font-size:1.2rem; font-weight:700; color:var(--text-primary); margin-bottom:8px;">Planner & Rules API Offline</h3>
                <p style="max-width:400px; font-size:0.9rem;">Backend routes for Maintenance Types, Rules, and Templates are currently missing. Once the backend is ready, this section will automatically populate.</p>
            </div>`;
        if (typeof lucide !== 'undefined') lucide.createIcons({ el: tc });
    }
}

// Expose to window
window.initPlanner = initPlanner;