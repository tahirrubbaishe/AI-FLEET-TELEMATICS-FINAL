// ==========================================
// VEHICLE INSPECTIONS MODULE (inspections.js)
// Pre-Trip & Post-Trip inspection reports
// Sources (merged by backend):
//   DVIR-<n>  = Driver App walk-around inspection (table: dvirs)
//   INS-<n>   = Workshop job inspection (table: inspections)
// List:   GET /api/maintenance/inspections            (light, no images)
// Detail: GET /api/maintenance/inspections/{source}/{record_id}  (signature + photos)
// ==========================================

let inspectionsData = [];
const _inspDetailCache = {};

// ------------------------------------------
// HELPERS
// ------------------------------------------
function _esc(str) {
    if (str === null || str === undefined) return '';
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function _normalizeType(type) {
    const t = String(type || '').toLowerCase();
    if (t === 'pre' || t === 'pre_trip' || t === 'pre-trip') return 'Pre-Trip';
    if (t === 'post' || t === 'post_trip' || t === 'post-trip') return 'Post-Trip';
    return type;
}

function _resultColor(result) {
    switch (String(result || '').toLowerCase()) {
        case 'passed': return '#10b981';
        case 'failed': return '#ef4444';
        default: return '#f59e0b';
    }
}

function _refreshIcons() {
    if (typeof safeCreateIcons === 'function') safeCreateIcons();
    else if (typeof lucide !== 'undefined') lucide.createIcons();
}

function _placeholder(icon, label, height) {
    const h = height || 90;
    return `
        <div style="height:${h}px; border-radius:10px; border:1px dashed #cbd5e1; background:#f8fafc; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:6px; color:#94a3b8; text-align:center; padding:6px;">
            <i data-lucide="${icon}" style="width:22px; height:22px;"></i>
            <span style="font-size:0.7rem; font-weight:600;">${_esc(label)}</span>
        </div>
    `;
}

function _photoTile(src, caption) {
    return `
        <div style="position:relative; border-radius:10px; overflow:hidden; border:1px solid #eef2f7; background:#f8fafc;">
            <img src="${_esc(src)}" alt="Inspection photo" style="width:100%; height:90px; object-fit:cover; display:block; cursor:zoom-in;"
                 onclick="window.open(this.src, '_blank')"
                 onerror="this.style.display='none'; this.parentElement.querySelector('.insp-photo-fallback').style.display='flex';">
            <div class="insp-photo-fallback" style="display:none; height:90px; flex-direction:column; align-items:center; justify-content:center; gap:6px; color:#94a3b8;">
                <i data-lucide="image-off" style="width:20px;"></i>
                <span style="font-size:0.68rem; font-weight:600;">Unavailable</span>
            </div>
            ${caption ? `<div style="font-size:0.65rem; font-weight:700; color:#64748b; padding:3px 6px; background:#fff;">${_esc(caption)}</div>` : ''}
        </div>
    `;
}

// ------------------------------------------
// LOAD & RENDER
// ------------------------------------------
function initInspections() {
    loadInspections();
}

async function loadInspections() {
    const tbody = document.getElementById('inspections-table-body');
    if (tbody) {
        tbody.innerHTML = '<tr><td colspan="8" style="text-align:center; padding:40px; color:var(--text-dim);">Loading inspections...</td></tr>';
    }

    try {
        const res = await fetch('/api/maintenance/inspections', { headers: authHeaders() });
        if (!res.ok) throw new Error('HTTP ' + res.status);
        const data = await res.json();
        inspectionsData = Array.isArray(data.inspections) ? data.inspections : [];
        renderInspectionsTable();
        updateInspectionStats();
    } catch (e) {
        console.error('Load inspections error:', e);
        inspectionsData = [];
        updateInspectionStats();
        if (tbody) {
            tbody.innerHTML = '<tr><td colspan="8" style="text-align:center; padding:40px; color:var(--text-dim);">Failed to load inspections. Check the backend console for details.</td></tr>';
        }
    }
}

function renderInspectionsTable() {
    const tbody = document.getElementById('inspections-table-body');
    if (!tbody) return;

    const typeFilter = document.getElementById('inspections-type-filter')?.value || '';
    const statusFilter = document.getElementById('inspections-status-filter')?.value || '';
    const search = (document.getElementById('inspections-search-input')?.value || '').trim().toLowerCase();

    const normalizedTypeFilter = typeFilter ? _normalizeType(typeFilter) : '';

    const filtered = inspectionsData.filter(insp => {
        if (normalizedTypeFilter && insp.type !== normalizedTypeFilter) return false;
        if (statusFilter && String(insp.result || '').toLowerCase() !== statusFilter) return false;
        if (search) {
            const haystack = `${insp.driver || ''} ${insp.vehicle || ''} ${insp.id || ''} ${insp.work_order_label || ''}`.toLowerCase();
            if (!haystack.includes(search)) return false;
        }
        return true;
    });

    if (filtered.length === 0) {
        tbody.innerHTML = '<tr><td colspan="8" style="text-align:center; padding:40px; color:var(--text-dim);">No inspections found</td></tr>';
        return;
    }

    tbody.innerHTML = filtered.map(insp => {
        const color = _resultColor(insp.result);
        const typeLabel = insp.type || '--';
        const isPre = typeLabel === 'Pre-Trip';
        const typeBg = isPre ? '#eef2ff' : '#fff7ed';
        const typeFg = isPre ? '#4f46e5' : '#ea580c';

        const dateStr = insp.date ? new Date(insp.date).toLocaleDateString() : '--';
        const timeStr = insp.date ? new Date(insp.date).toLocaleTimeString() : '';

        const failed = Number(insp.items_failed || 0);
        const itemsBadge = failed > 0
            ? `<span style="display:inline-flex; align-items:center; gap:4px; padding:4px 10px; border-radius:12px; font-size:0.72rem; font-weight:700; background:#ef444422; color:#ef4444; border:1px solid #ef444444;"><i data-lucide="x" style="width:12px;"></i>${failed} Failed</span>`
            : `<span style="display:inline-flex; align-items:center; gap:4px; padding:4px 10px; border-radius:12px; font-size:0.72rem; font-weight:700; background:#10b98122; color:#10b981; border:1px solid #10b98144;"><i data-lucide="check" style="width:12px;"></i>All Pass</span>`;

        const woChip = insp.work_order_label
            ? `<div style="font-size:0.68rem; font-weight:700; color:#ea580c; margin-top:2px;">${_esc(insp.work_order_label)}</div>`
            : '';

        return `
            <tr style="border-bottom:1px solid #e2e8f0;">
                <td style="padding:12px 14px; font-weight:700; color:var(--brand-primary);">#${_esc(insp.id)}${woChip}</td>
                <td style="padding:12px 14px;">${_esc(insp.driver || 'N/A')}</td>
                <td style="padding:12px 14px;">${_esc(insp.vehicle || 'N/A')}</td>
                <td style="padding:12px 14px;"><span style="font-size:0.72rem; padding:4px 8px; border-radius:6px; font-weight:700; background:${typeBg}; color:${typeFg};">${_esc(typeLabel)}</span></td>
                <td style="padding:12px 14px;">${dateStr}<div style="font-size:0.72rem; color:var(--text-dim);">${timeStr}</div></td>
                <td style="padding:12px 14px;"><span style="display:inline-block; padding:4px 10px; border-radius:12px; font-size:0.72rem; font-weight:700; background:${color}22; color:${color}; border:1px solid ${color}44;">${_esc(String(insp.result || 'Pending').toUpperCase())}</span></td>
                <td style="padding:12px 14px;">${itemsBadge}</td>
                <td style="padding:12px 14px;">
                    <button onclick="openInspectionDetailModal('${_esc(insp.id)}')" class="glass-btn" style="padding:6px 12px; font-size:0.72rem; font-weight:700;">
                        <i data-lucide="eye" style="width:12px; margin-right:4px;"></i>View Details
                    </button>
                </td>
            </tr>
        `;
    }).join('');

    _refreshIcons();
}

function updateInspectionStats() {
    const total = inspectionsData.length;
    const passed = inspectionsData.filter(i => String(i.result || '').toLowerCase() === 'passed').length;
    const failed = inspectionsData.filter(i => String(i.result || '').toLowerCase() === 'failed').length;

    const weekAgo = new Date();
    weekAgo.setDate(weekAgo.getDate() - 7);
    const weekCount = inspectionsData.filter(i => {
        if (!i.date) return false;
        const d = new Date(i.date);
        return !isNaN(d.getTime()) && d >= weekAgo;
    }).length;

    const setEl = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
    setEl('insp-total', total);
    setEl('insp-passed', passed);
    setEl('insp-failed', failed);
    setEl('insp-week', weekCount);
}

function filterInspections() {
    renderInspectionsTable();
}

function searchInspections() {
    renderInspectionsTable();
}

// ------------------------------------------
// DETAIL MODAL
// ------------------------------------------
function _renderInspectionDetail(insp, mediaLoaded) {
    const color = _resultColor(insp.result);
    const typeLabel = insp.type || '--';
    const isPre = typeLabel === 'Pre-Trip';

    // Header badge
    const badge = document.getElementById('insp-detail-type-badge');
    if (badge) {
        badge.textContent = typeLabel;
        badge.style.background = isPre ? '#eef2ff' : '#fff7ed';
        badge.style.color = isPre ? '#4f46e5' : '#ea580c';
    }

    const subtitle = document.getElementById('insp-detail-subtitle');
    if (subtitle) {
        const when = insp.date ? new Date(insp.date).toLocaleString() : '--';
        const wo = insp.work_order_label
            ? ` &nbsp;&bull;&nbsp; <span style="color:#ea580c; font-weight:700;">${_esc(insp.work_order_label)} created</span>`
            : '';
        subtitle.innerHTML = `#${_esc(insp.id)} &nbsp;&bull;&nbsp; ${_esc(insp.driver)} &nbsp;&bull;&nbsp; ${_esc(insp.vehicle)} &nbsp;&bull;&nbsp; ${_esc(when)} &nbsp; <span style="color:${color}; font-weight:700;">${_esc(String(insp.result || '').toUpperCase())}</span>${wo}`;
    }

    // Left: checklist (failed items first)
    const checklistEl = document.getElementById('insp-detail-checklist');
    if (checklistEl) {
        const items = Array.isArray(insp.checklist_items) ? insp.checklist_items.slice() : [];
        items.sort((a, b) => (a.status === 'fail' ? 0 : 1) - (b.status === 'fail' ? 0 : 1));
        if (items.length === 0) {
            checklistEl.innerHTML = '<div style="padding:20px; text-align:center; color:var(--text-dim); font-size:0.85rem;">No checklist data recorded.</div>';
        } else {
            checklistEl.innerHTML = items.map(item => {
                const issue = item.status === 'fail';
                const iconColor = issue ? '#ef4444' : '#10b981';
                const icon = issue ? 'x-circle' : 'check-circle';
                const label = issue ? 'Fail' : 'Pass';
                const bg = issue ? '#fef2f2' : '#fff';
                const border = issue ? '#fecaca' : '#eef2f7';
                const notes = (issue && item.notes)
                    ? `<div style="font-size:0.75rem; color:#b91c1c; margin:4px 0 0 24px;">${_esc(item.notes)}</div>`
                    : '';
                return `
                    <div style="padding:10px 12px; border-radius:10px; background:${bg}; border:1px solid ${border}; margin-bottom:8px;">
                        <div style="display:flex; align-items:center; justify-content:space-between; gap:10px;">
                            <span style="display:flex; align-items:center; gap:8px; font-size:0.85rem; font-weight:600; color:var(--text-primary);">
                                <i data-lucide="${icon}" style="width:16px; color:${iconColor};"></i>${_esc(item.label)}
                            </span>
                            <span style="font-size:0.72rem; font-weight:700; color:${iconColor};">${label}</span>
                        </div>
                        ${notes}
                    </div>
                `;
            }).join('');
        }
    }

    // Right: odometer
    const odoEl = document.getElementById('insp-detail-odometer');
    if (odoEl) {
        odoEl.innerHTML = `<span style="font-size:1.4rem; font-weight:800; color:var(--text-primary);">${Number(insp.odometer || 0).toLocaleString()}</span> <span style="font-size:0.8rem; color:var(--text-dim);">km</span>`;
    }

    // Right: photos grid
    const photosEl = document.getElementById('insp-detail-photos');
    if (photosEl) {
        if (!mediaLoaded) {
            photosEl.innerHTML = _placeholder('loader', 'Loading photos...', 90);
        } else {
            const photos = Array.isArray(insp.photos) ? insp.photos.filter(Boolean) : [];
            if (photos.length) {
                photosEl.innerHTML = photos.map((src, idx) =>
                    _photoTile(src, insp.source === 'dvir' && idx === 0 ? 'Odometer' : '')
                ).join('');
            } else if (insp.odometer_photo_unusable) {
                photosEl.innerHTML = _placeholder('image-off', 'Odometer photo was saved as a phone-local path, not viewable (app update pending)', 90);
            } else if (insp.photos_unusable > 0) {
                photosEl.innerHTML = _placeholder('image-off', `${insp.photos_unusable} photo(s) saved as phone-local paths, not viewable (app update pending)`, 90);
            } else {
                photosEl.innerHTML = _placeholder('image', 'No photos', 90);
            }
        }
    }

    // Right: signature
    const sigEl = document.getElementById('insp-detail-signature');
    if (sigEl) {
        if (!mediaLoaded) {
            sigEl.innerHTML = _placeholder('loader', 'Loading signature...', 90);
        } else if (insp.signature_url) {
            sigEl.innerHTML = `<div style="border-radius:10px; overflow:hidden; border:1px solid #eef2f7; background:#fff; padding:6px;">
                   <img src="${_esc(insp.signature_url)}" alt="Driver signature" style="width:100%; height:90px; object-fit:contain; display:block;"
                        onerror="this.style.display='none'; this.parentElement.querySelector('.insp-sig-fallback').style.display='flex';">
                   <div class="insp-sig-fallback" style="display:none; height:90px; flex-direction:column; align-items:center; justify-content:center; gap:6px; color:#94a3b8;">
                       <i data-lucide="pen-off" style="width:20px;"></i>
                       <span style="font-size:0.68rem; font-weight:600;">Unavailable</span>
                   </div>
               </div>`;
        } else {
            sigEl.innerHTML = insp.signature_unusable
                ? _placeholder('pen-off', 'Signature saved in an unreadable format', 90)
                : _placeholder('pen-tool', 'No signature', 90);
        }
    }

    _refreshIcons();
}

async function openInspectionDetailModal(id) {
    const insp = inspectionsData.find(i => String(i.id) === String(id));
    if (!insp) {
        if (typeof showNotification === 'function') showNotification('Inspection not found', 'warning');
        return;
    }

    const modal = document.getElementById('inspection-detail-modal');
    if (!modal) return;

    // 1) Open immediately with the light data we already have.
    const cached = _inspDetailCache[insp.id];
    _renderInspectionDetail(cached || insp, !!cached);
    modal.style.display = 'flex';
    if (cached) return;

    // 2) Fetch the heavy media (signature + photos) for just this record.
    try {
        const res = await fetch(`/api/maintenance/inspections/${encodeURIComponent(insp.source)}/${encodeURIComponent(insp.record_id)}`, { headers: authHeaders() });
        if (!res.ok) throw new Error('HTTP ' + res.status);
        const data = await res.json();
        const full = data.inspection || insp;
        _inspDetailCache[insp.id] = full;
        // Only redraw if the user is still looking at the same record.
        if (modal.style.display !== 'none') _renderInspectionDetail(full, true);
    } catch (e) {
        console.error('Load inspection detail error:', e);
        _renderInspectionDetail({ ...insp, photos: [], signature_url: null }, true);
        if (typeof showNotification === 'function') showNotification('Could not load photos/signature', 'warning');
    }
}

function closeInspectionDetailModal() {
    const modal = document.getElementById('inspection-detail-modal');
    if (modal) modal.style.display = 'none';
}

// ------------------------------------------
// EXPORTS
// ------------------------------------------
window.initInspections = initInspections;
window.loadInspections = loadInspections;
window.filterInspections = filterInspections;
window.searchInspections = searchInspections;
window.openInspectionDetailModal = openInspectionDetailModal;
window.closeInspectionDetailModal = closeInspectionDetailModal;
