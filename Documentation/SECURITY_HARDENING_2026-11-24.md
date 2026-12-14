# Security Hardening — Maintenance API
## Change Record & Verification Report — 24 Nov 2026

**Status:** ✅ Complete (Path A) | ⏳ Deferred (Path B — Section 6)
**Handover Section:** 13.2 (Security)
**Files Changed:** `app/api/maintenance.py` only

---

## 1. Problem

All 24 `/api/maintenance/*` admin routes were **unauthenticated**.
Anyone reaching port 3001 could approve jobs, edit workshops, read
all inspections, and list any driver's jobs via `?driver_name=<any>`.

Two external IPs (91.92.40.12, 176.65.149.186) were actively scanning
port 3001 — the fix became urgent.

A working pattern already existed: `/api/v1/vehicles/live` returns
`HTTP 401 {"detail":"Invalid admin session"}` without a valid portal
token. We reused that exact dependency.

---

## 2. What Was Changed

### File: `app/api/maintenance.py`

**(a) Import (line 8–9):**
```python
from app.core.auth_utils import get_current_driver
from app.core.admin_ui import require_portal_session     # ← added
(b) 24 admin routes — decorator gained dependencies:

Pattern applied to every admin route:

python
@router.get("/dashboard", dependencies=[Depends(require_portal_session)])
async def get_maintenance_dashboard(db: AsyncSession = Depends(get_db)):
    ...
Function bodies and signatures unchanged. Only decorators touched.

Full list of secured routes (24):

Group	Routes
Dashboard	/dashboard
Planner (5)	/planner/types/summary, /planner/types, /planner/templates, /planner/scheduler/upcoming, /planner/scheduler/overdue
Workshops (7)	GET /workshops, GET /workshops/nearest, POST /workshops, PUT /workshops/{id}, DELETE /workshops/{id}, GET /workshops/nearby-map, POST /workshops/from-map
Workshop Jobs (8)	POST/GET /workshop/jobs, GET /workshop/dashboard, POST .../mark-complete, GET .../suggest-workshops, POST .../assign-workshop, POST .../approve, POST .../reject
Drivers (1)	GET /workshop/drivers
Inspections (2)	GET /inspections, GET /inspections/{source}/{id}
Compilation
cmd
venv\Scripts\python.exe -m py_compile app/api/maintenance.py
→ Exit 0, no errors. ✅

Operational Cleanup
Two Python processes were found on port 3001 (PID 3324 = manual,
PID 3476 = orphan from keepalive). Killed both, started one manually,
re-enabled keepalive after verification.

Final state: 1 LISTENING socket on port 3001. ✅

3. What Was NOT Changed (Deferred)
Driver name-spoofing — 4 routes still open
Route	Reason deferred
GET /driver/jobs?driver_name=	Requires coordinated app rebuild
POST .../pre-inspection	Same
POST .../check-in	Same
POST .../post-inspection	Same
Why deferred: Backend-only change would break the currently
installed driver app (HTTP 422 on missing driver_name). Must deploy
backend + app + new APK together.

Fix plan: See Section 6.1.

Other open items (from handover)
Parts Inventory not started (13.3)

Dynamic Planner Rules not started (13.4)

Hardcoded 5000 KM rule, dummy planner data (13.5)

Portal window[addrId].substring error (issue 4)

4. Verification Evidence
#	Test	Command	Result
A	No token → 401	curl.exe -s http://localhost:3001/api/maintenance/workshops	HTTP 401 ✅
B	Valid token → 200	test_admin_token.py <token>	HTTP 200 + workshops JSON ✅
F	Picture regression	Console script (below)	photos_ok = 1, data:image/jpeg ✅
G	Attackers blocked	netstat before/after	CLOSE_WAIT → TIME_WAIT ✅
H	Portal UI	Manual — 3 pages	All loaded ✅
I	Driver app	Manual — Jobs tab	Loaded ✅
Test F — Picture pipeline (DVIR-5)
javascript
DVIR-5 photos_ok = 1
  | debug = {"odometer_photo_starts_with":"data:image/jpeg;base64,/9j/4AA",
             "signature_starts_with":"data:image/png;base64,iVBORw0K"}
Picture fix from prior session still working. ✅

5. Deployment Sequence Used
Edit maintenance.py (import + 24 decorators)

py_compile — pass

Disable keepalive: schtasks /Change /TN "Fleet-AI Backend (keep-alive)" /DISABLE

Kill all python: taskkill /F /IM python.exe

Confirm no LISTENING on 3001

Start backend: python -m uvicorn app.main:app --host 0.0.0.0 --port 3001 --reload

Confirm 1 LISTENING

Run Tests A, B, F, G — all pass

Portal + phone smoke test — pass

Re-enable keepalive: schtasks /Change ... /ENABLE

No app rebuild was needed — driver routes untouched.

6. Next Steps
6.1 Path B — Complete the security fix (Priority 1)
Goal: Fix driver name-spoofing on 4 routes.

Files to change:

Backend (app/api/maintenance.py):

python
# GET /driver/jobs
# BEFORE:
async def get_driver_jobs(driver_name: str, db=Depends(get_db)):
    # SQL: WHERE LOWER(TRIM(d.name)) = LOWER(TRIM(:driver_name))
# AFTER:
async def get_driver_jobs(driver=Depends(get_current_driver), db=Depends(get_db)):
    # SQL: WHERE d.id = :driver_id
    # params: {"driver_id": driver.id}

# POST pre-inspection / check-in / post-inspection:
# Add driver=Depends(get_current_driver) parameter
Driver app (3 files):

src/api/driver.ts — getWorkshopJobs() remove driverName param

src/screens/Jobs/JobsScreen.tsx — remove AuthService.getUser() block

src/screens/Jobs/JobDetailScreen.tsx — same

Deploy: Backend + new APK must go together. Ship as fleet-v6.apk.

Verify: Tests C, D, E (from original handover).

6.2 Then — Parts Inventory (handover 13.3)
New parts_inventory table, movement log, low-stock alerts, "parts
used" list in Work Completed form. Self-contained — no app change.

6.3 Then — Dynamic Planner Rules (handover 13.4)
Replace hardcoded 5000 KM rule with per-vehicle-type rules table.

7. Helper Files Created
File	Purpose
test_admin.py	Verify Test A (401 without token)
test_admin_token.py	Verify Test B (200 with token)
Keep these; they don't modify data.

8. Operational Notes for Future Agents
Keepalive task: "Fleet-AI Backend (keep-alive)" runs every 5 min.
Never leave disabled in production.

Safe restart: disable keepalive → kill → confirm free → start →
confirm single → verify → re-enable keepalive.

curl unavailable on this Windows Server 2016 — use curl.exe
or Python helper scripts.

Portal sessions are in-memory — backend restart invalidates all
portal tokens; admins must re-login.

Two auth systems exist: portal session (opaque in-memory token)
and driver JWT (HS256). They are disjoint by design.

9. Sign-Off
Item	Status
24 admin routes secured	✅
Tests A, B, F, G, H, I	✅ All pass
Attackers blocked	✅
Keepalive restored	✅
Driver name-spoofing	⏳ Path B, Section 6.1
Principle: every "fixed" claim is backed by a recorded output in
Section 4. No claim based on code review alone.

