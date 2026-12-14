// ==========================================
// JOBS / DISPATCH MODULE (jobs.js)
// ==========================================

let jobsTabState = 'all';
let jobsDashboardData = null;
let allDrivers = [];
let searchTimeout = null;
let currentJobsData = []; // Global variable to store jobs for View Modal

function convertUTCToPKT(utcString) {
    if (!utcString) return null;
    const d = new Date(utcString);
    if (isNaN(d.getTime())) return null;
    return new Date(d.getTime() + (5 * 60 * 60 * 1000));
}

function initJobsView() { loadJobsDashboard(); }

async function loadJobsDashboard() {
    try {
        const res = await fetch('/api/v1/driver/admin/jobs/stats', { headers: authHeaders() });
        if (!res.ok) throw new Error(`Failed to load jobs dashboard: ${res.status}`);
        jobsDashboardData = await res.json();
        renderJobsKPI(jobsDashboardData.kpis || {});
        switchJobsTab(jobsTabState);
    } catch (e) { console.error('Jobs dashboard error:', e); }
}

function renderJobsKPI(kpis) {
    const c = document.getElementById('jobs-kpi-cards');
    if (!c) return;
    const items = [
        { label: 'Total Jobs', value: kpis.total_jobs || 0, icon: 'clipboard-list', color: '#3b82f6' },
        { label: 'Assigned', value: kpis.assigned || 0, icon: 'user-plus', color: '#f59e0b' },
        { label: 'In Progress', value: kpis.in_progress || 0, icon: 'truck', color: '#10b981' },
        { label: 'Completed', value: kpis.completed || 0, icon: 'check-circle', color: '#10b981' },
        { label: 'Failed', value: kpis.failed || 0, icon: 'alert-circle', color: '#ef4444' },
    ];
    c.innerHTML = items.map(item => `
        <div class="dash-v2-kpi-card">
            <div class="kpi-main-interactive">
                <div class="kpi-visual-box"><i data-lucide="${item.icon}" style="width:100%;height:100%;opacity:0.3;"></i></div>
                <div class="kpi-content-box"><span class="kpi-label-top">${item.label}</span><h2 class="main-val">${item.value}</h2></div>
            </div>
        </div>
    `).join('');
    if (typeof lucide !== 'undefined') lucide.createIcons();
}

function switchJobsTab(tab) {
    jobsTabState = tab;
    document.querySelectorAll('.jobs-tab-btn').forEach(btn => {
        btn.classList.remove('active');
        btn.style.background = 'transparent';
        btn.style.color = 'var(--text-secondary)';
        if (btn.getAttribute('data-jtab') === tab) {
            btn.classList.add('active');
            btn.style.background = 'var(--brand-primary)';
            btn.style.color = '#fff';
        }
    });
    if (tab === 'all') renderAllJobs();
    else renderJobsByStatus(tab);
}

async function renderAllJobs() {
    const content = document.getElementById('jobs-tab-content');
    if (!content) return;
    content.innerHTML = '<div style="text-align:center; padding:40px; color:var(--text-dim);">Loading jobs...</div>';
    try {
        const res = await fetch('/api/v1/driver/admin/jobs?limit=100', { headers: authHeaders() });
        if (!res.ok) throw new Error('Failed to load jobs');
        const data = await res.json();
        currentJobsData = data.jobs || []; // Save data for modal
        renderJobsTable(data.jobs || []);
    } catch (e) {
        content.innerHTML = '<div style="padding:40px; text-align:center; color:var(--text-dim);">Error loading jobs</div>';
    }
}

async function renderJobsByStatus(status) {
    const content = document.getElementById('jobs-tab-content');
    if (!content) return;
    content.innerHTML = '<div style="text-align:center; padding:40px; color:var(--text-dim);">Loading jobs...</div>';
    try {
        const res = await fetch(`/api/v1/driver/admin/jobs?status=${status}&limit=100`, { headers: authHeaders() });
        if (!res.ok) throw new Error('Failed to load jobs');
        const data = await res.json();
        currentJobsData = data.jobs || []; // Save data for modal
        renderJobsTable(data.jobs || []);
    } catch (e) {
        content.innerHTML = '<div style="padding:40px; text-align:center; color:var(--text-dim);">Error loading jobs</div>';
    }
}

const JOB_STATUS_OPTIONS = [
    { value: 'pending', label: 'Pending' }, { value: 'assigned', label: 'Assigned' },
    { value: 'accepted', label: 'Accepted' }, { value: 'in_progress', label: 'In Progress' },
    { value: 'arrived', label: 'Arrived' }, { value: 'completed', label: 'Completed' },
    { value: 'rejected', label: 'Rejected' }, { value: 'cancelled', label: 'Cancelled' },
    { value: 'failed', label: 'Failed' }
];

function renderJobsTable(jobs) {
    const content = document.getElementById('jobs-tab-content');
    if (!content) return;
    if (jobs.length === 0) {
        content.innerHTML = '<div style="padding:40px; text-align:center; color:var(--text-dim);">No jobs found</div>';
        return;
    }
    let html = `
        <div style="display:flex; gap:10px; margin-bottom:16px;">
            <input type="text" id="job-search" placeholder="Search jobs..." onkeyup="filterJobs()" style="flex:1; padding:10px 14px; border-radius:8px; border:1px solid var(--border-light); background:var(--fleet-bg); color:var(--text-primary); font-size:0.85rem;">
            <select id="job-status-filter" onchange="filterJobs()" style="padding:10px 14px; border-radius:8px; border:1px solid var(--border-light); background:var(--fleet-bg); color:var(--text-primary); font-size:0.85rem;">
                <option value="">All Status</option>
                ${JOB_STATUS_OPTIONS.map(o => `<option value="${o.value}">${o.label}</option>`).join('')}
            </select>
        </div>
        <table class="modern-table" style="width:100%;"><thead><tr><th>Job ID</th><th>Title</th><th>Driver</th><th>Vehicle</th><th>Type</th><th>Priority</th><th>Status</th><th>Scheduled</th><th>Actions</th></tr></thead><tbody id="jobs-tbody"></tbody></table>
        <div style="margin-top:12px; color:var(--text-dim); font-size:0.8rem;">Showing ${jobs.length} jobs</div>
    `;
    content.innerHTML = html;
    jobs.forEach(job => {
        const tbody = document.getElementById('jobs-tbody');
        const row = document.createElement('tr');
        row.setAttribute('data-status', job.status);
        row.setAttribute('data-search', (job.id + ' ' + (job.title || '') + ' ' + (job.job_type || '')).toLowerCase());
        row.innerHTML = `
            <td><strong>${job.id}</strong></td><td>${job.title || 'N/A'}</td><td>${job.driver_name || 'N/A'}</td>
            <td>${job.vehicle_name || 'N/A'}</td><td>${job.job_type || 'N/A'}</td><td>${job.priority || 'N/A'}</td>
            <td>${job.status || 'N/A'}</td><td>${convertUTCToPKT(job.scheduled_start)?.toLocaleString() || 'N/A'}</td>
            <td style="white-space:nowrap;">
                <button onclick="openJobDetail(${job.id})" class="glass-btn" style="padding:4px 10px; font-size:0.75rem; border:none; border-radius:6px; background:var(--brand-primary); color:#fff;">View</button>
                <select onchange="updateJobStatusFromList(${job.id}, this)" style="padding:4px 8px; font-size:0.75rem; border-radius:6px; border:1px solid var(--border-light); background:var(--fleet-bg); color:var(--text-primary); cursor:pointer; margin-left:6px;">
                    ${JOB_STATUS_OPTIONS.map(opt => `<option value="${opt.value}"${opt.value === job.status ? ' selected' : ''}>${opt.label}</option>`).join('')}
                </select>
                <button onclick="deleteJobFromList(${job.id})" class="glass-btn" style="padding:4px 8px; font-size:0.75rem; border:none; border-radius:6px; background:var(--brand-danger); color:#fff; margin-left:6px;"><i data-lucide="trash-2" style="width:12px;"></i></button>
            </td>
        `;
        tbody.appendChild(row);
    });
    if (typeof lucide !== 'undefined') lucide.createIcons();
}

// --- NEW: View Job Detail Modal ---
function openJobDetail(jobId) {
    // Find job from the cached data
    const job = currentJobsData.find(j => j.id === jobId);
    if (!job) {
        if (typeof showNotification === 'function') showNotification('Job details not found', 'error');
        return;
    }

    const modal = document.createElement('div');
    modal.className = 'modal-overlay active';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.55);z-index:10001;display:flex;align-items:center;justify-content:center;backdrop-filter:blur(4px);';
    
    modal.innerHTML = `
        <div class="premium-card" style="width:600px; max-width:95%; padding:0; background:#fff; border-radius:16px; overflow:hidden; display:flex; flex-direction:column;">
            <div style="padding:20px 24px; border-bottom:1px solid #f1f5f9; display:flex; justify-content:space-between; align-items:center; background:#f8fafc;">
                <div>
                    <h3 style="margin:0; font-size:1.2rem; font-weight:800; color:#1e293b;">Job Details <span style="color:#6366f1;">#${job.id}</span></h3>
                    <p style="margin:4px 0 0; color:#64748b; font-size:0.85rem;">${job.title || 'Untitled Job'}</p>
                </div>
                <button onclick="this.closest('.modal-overlay').remove()" style="background:none; border:none; font-size:1.6rem; cursor:pointer; color:#94a3b8; padding:0; line-height:1;">&times;</button>
            </div>
            
            <div style="padding:24px; overflow-y:auto; max-height:70vh;">
                <div style="display:grid; grid-template-columns:1fr 1fr; gap:20px; margin-bottom:24px;">
                    <div>
                        <span style="font-size:0.7rem; color:#94a3b8; text-transform:uppercase; font-weight:800; letter-spacing:0.5px; display:block; margin-bottom:4px;">Driver</span>
                        <div style="font-weight:700; color:#1e293b; font-size:0.95rem;">${job.driver_name || 'N/A'}</div>
                    </div>
                    <div>
                        <span style="font-size:0.7rem; color:#94a3b8; text-transform:uppercase; font-weight:800; letter-spacing:0.5px; display:block; margin-bottom:4px;">Vehicle</span>
                        <div style="font-weight:700; color:#1e293b; font-size:0.95rem;">${job.vehicle_name || 'N/A'}</div>
                    </div>
                    <div>
                        <span style="font-size:0.7rem; color:#94a3b8; text-transform:uppercase; font-weight:800; letter-spacing:0.5px; display:block; margin-bottom:4px;">Type & Priority</span>
                        <div style="font-weight:700; color:#1e293b; font-size:0.95rem; text-transform:capitalize;">${job.job_type || 'N/A'} <span style="color:#cbd5e1;">|</span> ${job.priority || 'N/A'}</div>
                    </div>
                    <div>
                        <span style="font-size:0.7rem; color:#94a3b8; text-transform:uppercase; font-weight:800; letter-spacing:0.5px; display:block; margin-bottom:4px;">Status & Schedule</span>
                        <div style="font-weight:700; color:#6366f1; font-size:0.95rem; text-transform:capitalize;">${job.status || 'N/A'}</div>
                        <div style="font-size:0.8rem; color:#64748b; margin-top:2px;">${convertUTCToPKT(job.scheduled_start)?.toLocaleString() || 'Not scheduled'}</div>
                    </div>
                </div>

                <div style="background:#f8fafc; border-radius:12px; padding:16px; margin-bottom:24px; border:1px solid #e2e8f0;">
                    <div style="display:flex; gap:16px;">
                        <div style="flex:1;">
                            <span style="font-size:0.75rem; color:#64748b; font-weight:700; display:block; margin-bottom:4px; text-transform:uppercase;">Pickup Address</span>
                            <div style="font-size:0.9rem; color:#1e293b; font-weight:600;">${job.pickup_address || 'Not specified'}</div>
                        </div>
                        <div style="flex:1;">
                            <span style="font-size:0.75rem; color:#64748b; font-weight:700; display:block; margin-bottom:4px; text-transform:uppercase;">Delivery Address</span>
                            <div style="font-size:0.9rem; color:#1e293b; font-weight:600;">${job.delivery_address || 'Not specified'}</div>
                        </div>
                    </div>
                </div>

                <div>
                    <span style="font-size:0.75rem; color:#64748b; font-weight:700; display:block; margin-bottom:6px; text-transform:uppercase;">Description / Notes</span>
                    <div style="font-size:0.9rem; color:#475569; background:#f1f5f9; padding:14px; border-radius:8px; min-height:80px; line-height:1.5;">${job.description || 'No description provided.'}</div>
                </div>
            </div>

            <div style="padding:16px 24px; border-top:1px solid #f1f5f9; text-align:right; background:#f8fafc;">
                <button onclick="this.closest('.modal-overlay').remove()" class="glass-btn" style="padding:10px 24px; border:1px solid #e2e8f0; border-radius:8px; background:#fff; color:#64748b; font-weight:700; cursor:pointer; transition:0.2s;" onmouseover="this.style.background='#f1f5f9'" onmouseout="this.style.background='#fff'">Close</button>
            </div>
        </div>
    `;
    document.body.appendChild(modal);
}

function filterJobs() {
    const search = (document.getElementById('job-search')?.value || '').toLowerCase();
    const status = document.getElementById('job-status-filter')?.value || '';
    document.querySelectorAll('#jobs-tbody tr').forEach(row => {
        const rowStatus = row.getAttribute('data-status');
        const rowSearch = row.getAttribute('data-search');
        row.style.display = (!search || rowSearch.includes(search)) && (!status || rowStatus === status) ? '' : 'none';
    });
}

async function updateJobStatusFromList(jobId, selectEl) {
    const status = selectEl.value;
    selectEl.disabled = true;
    try {
        const res = await fetch(`/api/v1/driver/admin/jobs/${jobId}/status`, { method: 'PUT', headers: { ...authHeaders(), 'Content-Type': 'application/json' }, body: JSON.stringify({ status }) });
        if (!res.ok) throw new Error();
        if (typeof showNotification === 'function') showNotification(`Job #${jobId} updated to ${status}`, 'success');
        switchJobsTab(jobsTabState);
    } catch (e) {
        if (typeof showNotification === 'function') showNotification('Error updating status', 'error');
        selectEl.disabled = false;
    }
}

async function deleteJobFromList(jobId) {
    if (!confirm('Delete this job?')) return;
    try {
        const res = await fetch(`/api/v1/driver/admin/jobs/${jobId}`, { method: 'DELETE', headers: authHeaders() });
        if (!res.ok) throw new Error();
        if (typeof showNotification === 'function') showNotification(`Job #${jobId} deleted`, 'success');
        switchJobsTab(jobsTabState);
    } catch (e) {
        if (typeof showNotification === 'function') showNotification('Error deleting job', 'error');
    }
}

// --- Create Job Modal Logic ---
function openCreateJobModal() {
    const modal = document.getElementById('create-job-modal');
    if (modal) modal.style.display = 'flex';
    const select = document.getElementById('job-driver');
    if (select) select.innerHTML = '<option value="">Select Driver</option>';
    const searchInput = document.getElementById('job-driver-search');
    if (searchInput) searchInput.value = '';
}

function closeCreateJobModal() {
    const modal = document.getElementById('create-job-modal');
    if (modal) { modal.style.display = 'none'; document.getElementById('create-job-form')?.reset(); }
}

function searchDriversFromBackend() {
    const searchInput = document.getElementById('job-driver-search');
    const searchTerm = searchInput ? searchInput.value.trim() : '';
    const loadingEl = document.getElementById('driver-loading');
    const select = document.getElementById('job-driver');
    if (searchTimeout) clearTimeout(searchTimeout);
    if (!searchTerm) {
        if(select) select.innerHTML = '<option value="">Select Driver</option>';
        if(loadingEl) loadingEl.textContent = 'Type to search drivers...';
        return;
    }
    searchTimeout = setTimeout(async () => {
        if(loadingEl) loadingEl.textContent = 'Searching...';
        try {
            const res = await fetch(`/api/v1/drivers?search=${encodeURIComponent(searchTerm)}&page_size=100`, { headers: authHeaders() });
            const data = res.ok ? await res.json() : { drivers: [] };
            const drivers = data.drivers || data.items || [];
            if(select) select.innerHTML = '<option value="">Select Driver</option>' + drivers.map(d => `<option value="${d.id}">${d.name || 'Unknown'} ${d.employee_id ? '('+d.employee_id+')' : ''}</option>`).join('');
            if(loadingEl) loadingEl.textContent = `Found ${drivers.length} drivers`;
        } catch (e) {
            if(loadingEl) loadingEl.textContent = 'Search error';
        }
    }, 500);
}

document.addEventListener('submit', async (e) => {
    if (e.target && e.target.id === 'create-job-form') {
        e.preventDefault();
        const driverId = document.getElementById('job-driver').value;
        if (!driverId) { alert('Please select a driver'); return; }
        const jobData = {
            title: document.getElementById('job-title').value, driver_id: parseInt(driverId),
            job_type: document.getElementById('job-type').value, priority: document.getElementById('job-priority').value,
            description: document.getElementById('job-description').value,
            pickup_address: document.getElementById('job-pickup-address').value, delivery_address: document.getElementById('job-delivery-address').value
        };
        try {
            const res = await fetch('/api/v1/driver/admin/jobs/create', { method: 'POST', headers: { ...authHeaders(), 'Content-Type': 'application/json' }, body: JSON.stringify(jobData) });
            if (res.ok) { alert('Job created!'); closeCreateJobModal(); loadJobsDashboard(); }
            else { alert('Error creating job'); }
        } catch (err) { alert('Error creating job'); }
    }
});

// Exports
window.initJobsView = initJobsView;
window.loadJobsDashboard = loadJobsDashboard;
window.switchJobsTab = switchJobsTab;
window.openCreateJobModal = openCreateJobModal;
window.closeCreateJobModal = closeCreateJobModal;
window.searchDriversFromBackend = searchDriversFromBackend;
window.updateJobStatusFromList = updateJobStatusFromList;
window.deleteJobFromList = deleteJobFromList;
window.filterJobs = filterJobs;
window.openJobDetail = openJobDetail; // Exported the new function