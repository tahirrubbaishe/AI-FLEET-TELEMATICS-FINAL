// ==========================================
// ALERTS & NOTIFICATIONS MODULE (alerts.js) - Original
// ==========================================

let _alertsPageOffset = 0;
const _alertsPageLimit = 50;
let _alertsPageSearchTimeout = null;
let _alertsSummaryLoaded = false;
let _alertModalOffset = 0;
const _alertModalLimit = 20;
let _alertSearchTimeout = null;

function _escHtml(str) {
    if (!str) return '';
    return String(str).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}

// ==========================================
// 1. BELL ICON (Unread Count & Polling)
// ==========================================
async function fetchAlertUnreadCount() {
    if (!authToken) return;
    try {
        const res = await fetch('/api/fleet/fdb/alerts/unread-count', { headers: { 'Authorization': `Bearer ${authToken}` } });
        if (!res.ok) return;
        const data = await res.json();
        updateAlertBellBadge(data.unread);
    } catch (e) { console.error('Unread count error:', e); }
}

function updateAlertBellBadge(count) {
    const badge = document.getElementById('alert-badge');
    if (!badge) return;
    if (count > 0) {
        badge.textContent = count > 99 ? '99+' : count;
        badge.style.display = 'flex';
    } else {
        badge.style.display = 'none';
    }
}

// ==========================================
// 2. ALERTS PAGE (Sidebar wala view)
// ==========================================
function debounceAlertsPageSearch() {
    clearTimeout(_alertsPageSearchTimeout);
    _alertsPageSearchTimeout = setTimeout(() => { _alertsPageOffset = 0; loadAlertsPage(); }, 300);
}

async function loadAlertsPage() {
    const type = document.getElementById('alerts-page-type')?.value || '';
    const severity = document.getElementById('alerts-page-severity')?.value || '';
    const dateFrom = document.getElementById('alerts-page-date-from')?.value || '';
    const dateTo = document.getElementById('alerts-page-date-to')?.value || '';
    const vehicle = document.getElementById('alerts-page-vehicle')?.value || '';
    const isRead = document.getElementById('alerts-page-read')?.value || '';

    const params = new URLSearchParams();
    if (type) params.set('alert_type', type);
    if (severity) params.set('severity', severity);
    if (dateFrom) params.set('date_from', dateFrom);
    if (dateTo) params.set('date_to', dateTo);
    if (vehicle) params.set('vehicle', vehicle);
    if (isRead !== '') params.set('is_read', isRead);
    params.set('limit', _alertsPageLimit);
    params.set('offset', _alertsPageOffset);

    try {
        const res = await fetch(`/api/fleet/fdb/alerts?${params}`, { headers: { 'Authorization': `Bearer ${authToken}` } });
        if (!res.ok) throw new Error('Failed');
        
        const data = await res.json();
        renderAlertsPageStats(data.total, data.unread);
        renderAlertsPageTable(data.alerts);
        renderAlertsPagePagination(data.total);
        updateAlertBellBadge(data.unread);
        loadAlertsSummary();

        const title = document.getElementById('alerts-page-title');
        if (title) {
            let filterText = [];
            if (type) filterText.push(type.replace(/_/g, ' '));
            if (severity) filterText.push(severity);
            if (dateFrom || dateTo) filterText.push(`${dateFrom || 'start'} to ${dateTo || 'now'}`);
            title.textContent = filterText.length ? `Alerts: ${filterText.join(' | ')}` : 'All Alerts';
        }
    } catch (e) {
        console.error('Alerts page load error:', e);
        document.getElementById('alerts-page-body').innerHTML = '<tr><td colspan="10" style="padding:40px; text-align:center; color:var(--brand-danger);">Failed to load alerts</td></tr>';
    }
}

function renderAlertsPageStats(total, unread) {
    const el = document.getElementById('alerts-page-stats');
    if (!el) return;
    el.innerHTML = `
        <div class="fleet-kpi-card" style="background:var(--fleet-card-bg); border:1px solid var(--fleet-border); border-radius:16px; padding:20px;">
            <div style="display:flex; align-items:center; gap:12px; margin-bottom:8px;"><div style="width:40px; height:40px; border-radius:12px; background:rgba(59,130,246,0.12); display:flex; align-items:center; justify-content:center;"><i data-lucide="bell" style="width:20px; height:20px; color:#3b82f6;"></i></div><span style="font-size:12px; color:var(--fleet-muted); text-transform:uppercase; font-weight:700;">Total</span></div>
            <div style="font-size:28px; font-weight:800; color:var(--fleet-text);">${total}</div>
        </div>
        <div class="fleet-kpi-card" style="background:var(--fleet-card-bg); border:1px solid var(--fleet-border); border-radius:16px; padding:20px;">
            <div style="display:flex; align-items:center; gap:12px; margin-bottom:8px;"><div style="width:40px; height:40px; border-radius:12px; background:rgba(239,68,68,0.12); display:flex; align-items:center; justify-content:center;"><i data-lucide="alert-circle" style="width:20px; height:20px; color:#ef4444;"></i></div><span style="font-size:12px; color:var(--fleet-muted); text-transform:uppercase; font-weight:700;">Unread</span></div>
            <div style="font-size:28px; font-weight:800; color:#ef4444;">${unread}</div>
        </div>
        <div class="fleet-kpi-card" style="background:var(--fleet-card-bg); border:1px solid var(--fleet-border); border-radius:16px; padding:20px;">
            <div style="display:flex; align-items:center; gap:12px; margin-bottom:8px;"><div style="width:40px; height:40px; border-radius:12px; background:rgba(245,158,11,0.12); display:flex; align-items:center; justify-content:center;"><i data-lucide="alert-triangle" style="width:20px; height:20px; color:#f59e0b;"></i></div><span style="font-size:12px; color:var(--fleet-muted); text-transform:uppercase; font-weight:700;">Read</span></div>
            <div style="font-size:28px; font-weight:800; color:#f59e0b;">${Math.max(0, total - unread)}</div>
        </div>
    `;
    if (typeof lucide !== 'undefined') lucide.createIcons();
}

function renderAlertsPageTable(alerts) {
    const tbody = document.getElementById('alerts-page-body');
    if (!tbody) return;
    if (!alerts || alerts.length === 0) {
        tbody.innerHTML = '<tr><td colspan="10" style="padding:60px; text-align:center; color:var(--fleet-muted);"><i data-lucide="bell-off" style="width:48px; height:48px; margin-bottom:12px; opacity:0.3;"></i><br>No alerts found</td></tr>';
        if (typeof lucide !== 'undefined') lucide.createIcons();
        return;
    }

    const sevIcons = { critical: 'alert-circle', warning: 'alert-triangle', info: 'info' };
    const sevColors = { critical: '#ef4444', warning: '#f59e0b', info: '#3b82f6' };
    const sevBg = { critical: 'rgba(239,68,68,0.12)', warning: 'rgba(245,158,11,0.12)', info: 'rgba(59,130,246,0.12)' };
    const typeLabels = { 'hard_acceleration': 'Hard Acceleration', 'hard_braking': 'Hard Braking', 'hard_cornering': 'Hard Cornering', 'overspeed': 'Overspeed', 'speed_alert': 'Speed Alert', 'device_moving': 'Moving', 'device_stopped': 'Stopped', 'device_online': 'Online', 'device_offline': 'Offline', 'ignition_on': 'Ignition On', 'ignition_off': 'Ignition Off', 'driver_changed': 'Driver Changed', 'jamming': 'GPS Jamming', 'fatigue_driving': 'Fatigue Driving', 'accident': 'Accident', 'low_battery': 'Low Battery', 'power_off': 'Power Off', 'fault': 'Device Fault', 'excessive_idle': 'Excessive Idle', 'idle_alert': 'Idle Alert', 'maintenance': 'Maintenance', 'imei_missing': 'IMEI Missing', 'geofence_enter': 'Geofence Enter', 'geofence_exit': 'Geofence Exit', 'custom_alert': 'Custom Alert' };

    tbody.innerHTML = alerts.map(a => {
        const icon = sevIcons[a.severity] || 'bell';
        const color = sevColors[a.severity] || '#6b7280';
        const bg = sevBg[a.severity] || 'rgba(107,114,128,0.12)';
        const time = new Date(a.created_at).toLocaleString('en-US', { month:'short', day:'numeric', hour:'2-digit', minute:'2-digit' });
        const readStyle = a.is_read ? 'opacity:0.55;' : '';
        const label = typeLabels[a.alert_type] || a.alert_type.replace(/_/g, ' ');
        const ackBtn = a.is_acknowledged ? `<span style="padding:3px 8px; border-radius:6px; background:rgba(34,197,94,0.12); color:#22c55e; font-size:10px; font-weight:700;">ACK</span>` : `<button onclick="event.stopPropagation(); acknowledgeAlert(${a.id}); loadAlertsPage();" style="padding:4px 10px; border-radius:6px; border:1px solid rgba(34,197,94,0.3); background:rgba(34,197,94,0.08); color:#22c55e; font-size:10px; font-weight:700; cursor:pointer;">Acknowledge</button>`;
        const actionTd = `<select onclick="event.stopPropagation()" onchange="setAlertAction(${a.id}, this.value); loadAlertsPage(); this.value=''" style="padding:4px 8px; border-radius:6px; border:1px solid var(--fleet-border); background:var(--fleet-card-bg); color:var(--fleet-text); font-size:10px; cursor:pointer;"><option value="">${a.action_taken ? a.action_taken.charAt(0).toUpperCase() + a.action_taken.slice(1) : 'Action...'}</option><option value="escalated">Escalate</option><option value="dismissed">Dismiss</option><option value="assigned">Assign</option><option value="resolved">Resolve</option></select>`;
        
        return `<tr style="${readStyle} border-bottom:1px solid var(--fleet-border); cursor:pointer; transition:background 0.15s;" onmouseover="this.style.background='var(--fleet-hover,rgba(59,130,246,0.04))'" onmouseout="this.style.background=''" onclick="markAlertRead(${a.id}); loadAlertsPage();">
            <td style="padding:10px 16px;"><i data-lucide="${icon}" style="width:18px; height:18px; color:${color};"></i></td>
            <td style="padding:10px 16px; font-weight:700; font-size:13px; white-space:nowrap;">${_escHtml(a.vehicle)}</td>
            <td style="padding:10px 16px;"><span style="padding:3px 10px; border-radius:6px; background:${bg}; color:${color}; font-size:11px; font-weight:700; white-space:nowrap;">${label}</span></td>
            <td style="padding:10px 16px;"><span class="alert-severity-badge ${a.severity}" style="text-transform:capitalize;">${a.severity}</span></td>
            <td style="padding:10px 16px; font-weight:600; font-size:13px; white-space:nowrap;">${_escHtml(a.title)}</td>
            <td style="padding:10px 16px; font-size:12px; color:var(--fleet-muted); max-width:280px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${_escHtml(a.message || '')}</td>
            <td style="padding:10px 16px; font-size:12px; color:var(--fleet-muted); white-space:nowrap;">${time}</td>
            <td style="padding:10px 16px; white-space:nowrap;" onclick="event.stopPropagation()">${ackBtn}</td>
            <td style="padding:10px 16px; white-space:nowrap;" onclick="event.stopPropagation()">${actionTd}</td>
            <td style="padding:10px 16px; white-space:nowrap;" onclick="event.stopPropagation()">
                <div style="display:flex; gap:4px; align-items:center;">
                    <button onclick="event.stopPropagation(); shareAlertEmail('${_escHtml(a.title)}', '${_escHtml(a.vehicle)}', '${_escHtml(a.message || '')}', '${a.severity}')" title="Email" style="padding:4px 6px; border-radius:6px; border:1px solid rgba(59,130,246,0.3); background:rgba(59,130,246,0.08); color:#3b82f6; cursor:pointer;"><i data-lucide="mail" style="width:12px; height:12px;"></i></button>
                    <button onclick="event.stopPropagation(); shareAlertWhatsApp('${_escHtml(a.title)}', '${_escHtml(a.vehicle)}', '${_escHtml(a.message || '')}', '${a.severity}')" title="WhatsApp" style="padding:4px 6px; border-radius:6px; border:1px solid rgba(37,211,102,0.3); background:rgba(37,211,102,0.08); color:#25d366; cursor:pointer;"><i data-lucide="message-circle" style="width:12px; height:12px;"></i></button>
                    <button onclick="event.stopPropagation(); copyAlertLink(${a.id}, '${_escHtml(a.title)}', '${_escHtml(a.vehicle)}', '${_escHtml(a.message || '')}')" title="Copy" style="padding:4px 6px; border-radius:6px; border:1px solid rgba(168,85,247,0.3); background:rgba(168,85,247,0.08); color:#a855f7; cursor:pointer;"><i data-lucide="copy" style="width:12px; height:12px;"></i></button>
                    ${a.alert_type === 'custom_alert' ? `<button onclick="event.stopPropagation(); deleteCustomAlert(${a.id}, '${_escHtml(a.title)}')" title="Delete custom alert" style="padding:4px 8px; border-radius:6px; border:1px solid rgba(239,68,68,0.5); background:rgba(239,68,68,0.15); color:#ef4444; cursor:pointer; font-size:10px; font-weight:800;"><i data-lucide="trash-2" style="width:11px; height:11px;"></i> Delete</button>` : `<button onclick="event.stopPropagation(); dismissAlert(${a.id})" title="Dismiss" style="padding:4px 6px; border-radius:6px; border:1px solid rgba(239,68,68,0.3); background:rgba(239,68,68,0.08); color:#ef4444; cursor:pointer;"><i data-lucide="x" style="width:12px; height:12px;"></i></button>`}
                </div>
            </td>
        </tr>`;
    }).join('');

    if (typeof lucide !== 'undefined') lucide.createIcons();
}

function renderAlertsPagePagination(total) {
    const el = document.getElementById('alerts-page-pagination');
    if (!el) return;
    const totalPages = Math.ceil(total / _alertsPageLimit);
    const currentPage = Math.floor(_alertsPageOffset / _alertsPageLimit) + 1;
    el.innerHTML = `
        <span style="font-size:12px; color:var(--fleet-muted);">Showing ${_alertsPageOffset + 1}-${Math.min(_alertsPageOffset + _alertsPageLimit, total)} of ${total}</span>
        <div style="display:flex; gap:8px;">
            <button class="glass-btn secondary" style="padding:6px 14px; font-size:12px;" ${currentPage <= 1 ? 'disabled' : ''} onclick="_alertsPageOffset = Math.max(0, _alertsPageOffset - _alertsPageLimit); loadAlertsPage();">Previous</button>
            <span style="padding:6px 14px; font-size:12px; color:var(--fleet-muted);">Page ${currentPage} of ${totalPages}</span>
            <button class="glass-btn secondary" style="padding:6px 14px; font-size:12px;" ${currentPage >= totalPages ? 'disabled' : ''} onclick="_alertsPageOffset += _alertsPageLimit; loadAlertsPage();">Next</button>
        </div>
    `;
}

// ==========================================
// 3. ALERTS SUMMARY CARDS (Top 3 Cards + Trend Chart)
// ==========================================
async function loadAlertsSummary() {
    if (_alertsSummaryLoaded) return;
    const el = document.getElementById('alerts-dashboard-cards');
    if (!el) return;
    try {
        const [summaryRes, contextRes] = await Promise.all([
            fetch('/api/fleet/fdb/alerts/summary', { headers: { 'Authorization': `Bearer ${authToken}` } }),
            fetch('/api/fleet/fdb/alerts/severity-context', { headers: { 'Authorization': `Bearer ${authToken}` } })
        ]);
        if (!summaryRes.ok) throw new Error('Failed');
        const data = await summaryRes.json();
        if (contextRes.ok) { data.severityContext = await contextRes.json(); }
        renderAlertDashboardCards(data);
        _alertsSummaryLoaded = true;
    } catch (e) { console.error('Alerts summary error:', e); }
}

function renderAlertDashboardCards(data) {
    const el = document.getElementById('alerts-dashboard-cards');
    if (!el) return;

    const brk = data.behavior?.hard_braking || 0;
    const acc = data.behavior?.hard_acceleration || 0;
    const crn = data.behavior?.hard_cornering || 0;
    const idle = data.behavior?.idle || 0;
    const spd = data.behavior?.overspeed || 0;
    const harsh = data.behavior?.harsh_driving || 0;
    
    const critCount = data.severity?.critical || 0;
    const warnCount = data.severity?.warning || 0;
    const infoCount = data.severity?.info || 0;
    const totalSev = critCount + warnCount + infoCount || 1;
    const critPct = Math.round(critCount / totalSev * 100);
    const warnPct = Math.round(warnCount / totalSev * 100);
    const infoPct = 100 - critPct - warnPct;
    const topVehicles = (data.top_vehicles || []).slice(0, 5);

    el.innerHTML = `
        <!-- CARD 1: Eco Driving -->
        <div style="background:var(--fleet-card-bg); border:1px solid var(--fleet-border); border-radius:16px; padding:20px; display:flex; flex-direction:column; gap:14px;">
            <div style="display:flex; align-items:center; justify-content:space-between;">
                <div style="display:flex; align-items:center; gap:10px;"><div style="width:36px; height:36px; border-radius:10px; background:rgba(34,197,94,0.12); display:flex; align-items:center; justify-content:center;"><i data-lucide="leaf" style="width:18px; height:18px; color:#22c55e;"></i></div><span style="font-size:14px; font-weight:800; color:var(--fleet-text);">Eco Driving</span></div>
            </div>
            <div style="display:flex; flex-direction:column; gap:8px;">
                <div style="padding:8px 12px; background:rgba(239,68,68,0.06); border-radius:8px;"><div style="display:flex; justify-content:space-between; align-items:center;"><span style="font-size:11px; font-weight:600;">Hard Braking</span><span style="font-size:15px; font-weight:800; color:#ef4444;">${brk}</span></div></div>
                <div style="padding:8px 12px; background:rgba(245,158,11,0.06); border-radius:8px;"><div style="display:flex; justify-content:space-between; align-items:center;"><span style="font-size:11px; font-weight:600;">Hard Acceleration</span><span style="font-size:15px; font-weight:800; color:#f59e0b;">${acc}</span></div></div>
                <div style="padding:8px 12px; background:rgba(168,85,247,0.06); border-radius:8px;"><div style="display:flex; justify-content:space-between; align-items:center;"><span style="font-size:11px; font-weight:600;">Hard Cornering</span><span style="font-size:15px; font-weight:800; color:#a855f7;">${crn}</span></div></div>
                <div style="padding:8px 12px; background:rgba(59,130,246,0.06); border-radius:8px;"><div style="display:flex; justify-content:space-between; align-items:center;"><span style="font-size:11px; font-weight:600;">Excessive Idle</span><span style="font-size:15px; font-weight:800; color:#3b82f6;">${idle}</span></div></div>
            </div>
        </div>
        <!-- CARD 2: Severity Breakdown -->
        <div style="background:var(--fleet-card-bg); border:1px solid var(--fleet-border); border-radius:16px; padding:20px; display:flex; flex-direction:column; gap:16px;">
            <div style="display:flex; align-items:center; gap:10px;"><div style="width:36px; height:36px; border-radius:10px; background:rgba(245,158,11,0.12); display:flex; align-items:center; justify-content:center;"><i data-lucide="pie-chart" style="width:18px; height:18px; color:#f59e0b;"></i></div><span style="font-size:14px; font-weight:800; color:var(--fleet-text);">Severity Breakdown</span></div>
            <div style="display:flex; flex-direction:column; gap:12px;">
                <div style="padding:10px 12px; background:rgba(239,68,68,0.06); border-radius:10px;"><div style="display:flex; justify-content:space-between; align-items:center;"><span style="font-size:12px; font-weight:600; color:#ef4444;">Critical</span><span style="font-size:16px; font-weight:800; color:#ef4444;">${critCount} <small style="font-size:11px;">(${critPct}%)</small></span></div></div>
                <div style="padding:10px 12px; background:rgba(245,158,11,0.06); border-radius:10px;"><div style="display:flex; justify-content:space-between; align-items:center;"><span style="font-size:12px; font-weight:600; color:#f59e0b;">Warning</span><span style="font-size:16px; font-weight:800; color:#f59e0b;">${warnCount} <small style="font-size:11px;">(${warnPct}%)</small></span></div></div>
                <div style="padding:10px 12px; background:rgba(59,130,246,0.06); border-radius:10px;"><div style="display:flex; justify-content:space-between; align-items:center;"><span style="font-size:12px; font-weight:600; color:#3b82f6;">Info</span><span style="font-size:16px; font-weight:800; color:#3b82f6;">${infoCount} <small style="font-size:11px;">(${infoPct}%)</small></span></div></div>
            </div>
        </div>
        <!-- CARD 3: Top Offenders -->
        <div style="background:var(--fleet-card-bg); border:1px solid var(--fleet-border); border-radius:16px; padding:20px; display:flex; flex-direction:column; gap:16px;">
            <div style="display:flex; align-items:center; gap:10px;"><div style="width:36px; height:36px; border-radius:10px; background:rgba(239,68,68,0.12); display:flex; align-items:center; justify-content:center;"><i data-lucide="trophy" style="width:18px; height:18px; color:#ef4444;"></i></div><span style="font-size:14px; font-weight:800; color:var(--fleet-text);">Top Offenders</span></div>
            <div style="display:flex; flex-direction:column; gap:8px;">
                ${topVehicles.length === 0 ? '<div style="text-align:center; color:var(--fleet-muted); font-size:12px; padding:20px;">No data available</div>' :
                topVehicles.map((v, i) => {
                    const maxTotal = topVehicles[0]?.total || 1;
                    const barWidth = Math.round(v.total / maxTotal * 100);
                    const rankColors = ['#ef4444', '#f59e0b', '#3b82f6', '#8b5cf6', '#6b7280'];
                    const rankColor = rankColors[i] || '#6b7280';
                    return `<div style="display:flex; align-items:center; gap:10px; padding:8px 10px; background:rgba(255,255,255,0.02); border-radius:8px;"><span style="width:20px; height:20px; border-radius:50%; background:${rankColor}; color:#fff; display:flex; align-items:center; justify-content:center; font-size:10px; font-weight:800;">${i + 1}</span><div style="flex:1;"><div style="display:flex; justify-content:space-between; margin-bottom:4px;"><span style="font-size:12px; font-weight:700;">${_escHtml(v.vehicle)}</span><span style="font-size:11px; color:var(--fleet-muted);">${v.total}</span></div><div style="width:100%; height:4px; background:rgba(255,255,255,0.05); border-radius:2px;"><div style="height:100%; width:${barWidth}%; background:${rankColor}; border-radius:2px;"></div></div></div></div>`;
                }).join('')}
            </div>
        </div>
    `;
    if (typeof lucide !== 'undefined') lucide.createIcons();
    renderAlertTrendChart(data.daily_trend || []);
}

function renderAlertTrendChart(daily) {
    const el = document.getElementById('alerts-trend-chart');
    if (!el || !daily || daily.length === 0) { if (el) el.innerHTML = ''; return; }

    const maxCount = Math.max(...daily.map(d => d.count), 1);
    const weekDays = ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];

    el.innerHTML = `
        <div style="background:var(--fleet-card-bg); border:1px solid var(--fleet-border); border-radius:16px; padding:24px;">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:20px;">
                <div style="display:flex; align-items:center; gap:12px;"><div style="width:40px; height:40px; border-radius:12px; background:linear-gradient(135deg, rgba(59,130,246,0.15), rgba(139,92,246,0.15)); display:flex; align-items:center; justify-content:center;"><i data-lucide="bar-chart-3" style="width:20px; height:20px; color:#3b82f6;"></i></div><div><div style="font-size:15px; font-weight:800; color:var(--fleet-text);">Alert Trend</div><div style="font-size:11px; color:var(--fleet-muted);">Last ${daily.length} days overview</div></div></div>
            </div>
            <div style="position:relative; height:160px;">
                <div style="position:absolute; top:8px; left:36px; right:0; bottom:24px; display:flex; align-items:flex-end; gap:${Math.max(2, 8 - daily.length)}px;">
                    ${daily.map((d, i) => {
                        const h = Math.max(3, (d.count / maxCount) * 100);
                        const dayName = weekDays[new Date(d.date).getDay()];
                        return `<div style="flex:1; display:flex; flex-direction:column; align-items:center; height:100%; justify-content:flex-end;">
                            <div style="width:100%; max-width:${daily.length > 10 ? 28 : 36}px; height:${h}%; border-radius:4px 4px 0 0; background:linear-gradient(180deg, #3b82f6, #2563eb); opacity:0.8;"></div>
                            <div style="font-size:9px; color:var(--fleet-muted); margin-top:4px;">${dayName}</div>
                        </div>`;
                    }).join('')}
                </div>
            </div>
        </div>
    `;
    if (typeof lucide !== 'undefined') lucide.createIcons();
}

// ==========================================
// 4. ACTIONS
// ==========================================
async function markAlertRead(id) { try { await fetch('/api/fleet/fdb/alerts/mark-read', { method: 'POST', headers: { 'Authorization': `Bearer ${authToken}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ alert_ids: [id] }) }); fetchAlertUnreadCount(); } catch (e) {} }
async function markAllAlertsRead() { try { await fetch('/api/fleet/fdb/alerts/mark-read', { method: 'POST', headers: { 'Authorization': `Bearer ${authToken}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ all: true }) }); loadAlertsPage(); loadAlertModalData(); fetchAlertUnreadCount(); } catch (e) {} }
async function acknowledgeAlert(id) { try { await fetch(`/api/fleet/fdb/alerts/${id}/acknowledge`, { method: 'PUT', headers: { 'Authorization': `Bearer ${authToken}`, 'Content-Type': 'application/json' } }); loadAlertsPage(); loadAlertModalData(); fetchAlertUnreadCount(); } catch (e) {} }
async function setAlertAction(id, action) { try { await fetch(`/api/fleet/fdb/alerts/${id}/action`, { method: 'PUT', headers: { 'Authorization': `Bearer ${authToken}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ action }) }); loadAlertsPage(); } catch (e) {} }
async function dismissAlert(id) { if (!confirm('Dismiss this alert permanently?')) return; try { await fetch(`/api/fleet/fdb/alerts/${id}/dismiss`, { method: 'DELETE', headers: { 'Authorization': `Bearer ${authToken}` } }); loadAlertsPage(); fetchAlertUnreadCount(); } catch (e) {} }
function shareAlertEmail(t, v, m, s) { window.open(`mailto:?subject=${encodeURIComponent(`[Fleet Alert] ${t} - ${v}`)}&body=${encodeURIComponent(`Alert: ${t}\nVehicle: ${v}\nSeverity: ${s}\nDetails: ${m}`)}`, '_blank'); }
function shareAlertWhatsApp(t, v, m, s) { window.open(`https://wa.me/?text=${encodeURIComponent(`🚨 *Fleet Alert*\n\n*${t}*\nVehicle: ${v}\nSeverity: ${s}\n${m}`)}`, '_blank'); }
function copyAlertLink(id, t, v, m) { navigator.clipboard.writeText(`Alert #${id}: ${t} | Vehicle: ${v} | ${m}`).then(() => { alert('Copied!'); }); }

// ==========================================
// 5. BELL MODAL (Ghanti click)
// ==========================================
function openAlertModal() {
    const modal = document.getElementById('alert-modal');
    if (!modal) return;
    modal.style.display = 'flex';
    _alertModalOffset = 0;
    loadAlertModalData();
    if (typeof lucide !== 'undefined') lucide.createIcons();
}
function closeAlertModal() { const modal = document.getElementById('alert-modal'); if (modal) modal.style.display = 'none'; }
function debounceAlertSearch() { clearTimeout(_alertSearchTimeout); _alertSearchTimeout = setTimeout(() => { _alertModalOffset = 0; loadAlertModalData(); }, 300); }

async function loadAlertModalData() {
    const type = document.getElementById('alert-filter-type')?.value || '';
    const severity = document.getElementById('alert-filter-severity')?.value || '';
    const vehicle = document.getElementById('alert-filter-vehicle')?.value || '';

    const params = new URLSearchParams();
    if (type) params.set('alert_type', type);
    if (severity) params.set('severity', severity);
    if (vehicle) params.set('vehicle', vehicle);
    params.set('limit', _alertModalLimit);
    params.set('offset', _alertModalOffset);

    try {
        const res = await fetch(`/api/fleet/fdb/alerts?${params}`, { headers: { 'Authorization': `Bearer ${authToken}` } });
        if (!res.ok) throw new Error('Failed');
        const data = await res.json();
        
        document.getElementById('alert-modal-stats').innerHTML = `<div style="display:flex; gap:16px; font-size:13px;"><span>Total: <b>${data.total}</b></span><span style="color:#ef4444;">Unread: <b>${data.unread}</b></span></div>`;
        const list = document.getElementById('alert-modal-list');
        if (!data.alerts || data.alerts.length === 0) {
            list.innerHTML = '<div style="padding:40px; text-align:center; color:var(--fleet-muted);">No alerts found</div>';
            return;
        }
        list.innerHTML = data.alerts.map(a => `
            <div style="padding:12px 0; border-bottom:1px solid var(--fleet-border); display:flex; gap:12px;">
                <div style="width:8px; height:8px; border-radius:50%; background:${a.severity === 'critical' ? '#ef4444' : a.severity === 'warning' ? '#f59e0b' : '#3b82f6'}; margin-top:6px;"></div>
                <div style="flex:1;"><div style="font-weight:700; font-size:13px;">${a.title} <span style="font-size:11px; font-weight:400; color:var(--fleet-muted);">(${a.vehicle})</span></div><div style="font-size:12px; color:var(--fleet-muted); margin-top:4px;">${a.message || ''}</div></div>
                <div style="font-size:11px; color:var(--fleet-muted); white-space:nowrap;">${new Date(a.created_at).toLocaleTimeString()}</div>
            </div>
        `).join('');
        updateAlertBellBadge(data.unread);
    } catch (e) { console.error('Modal error:', e); }
}

// Initialize
document.addEventListener('DOMContentLoaded', () => {
    if (authToken) fetchAlertUnreadCount();
    setInterval(() => { if (authToken) fetchAlertUnreadCount(); }, 30000);
});

window.loadAlertsPage = loadAlertsPage;
window.markAllAlertsRead = markAllAlertsRead;
window.acknowledgeAlert = acknowledgeAlert;
window.openAlertModal = openAlertModal;
window.closeAlertModal = closeAlertModal;
window.debounceAlertsPageSearch = debounceAlertsPageSearch;