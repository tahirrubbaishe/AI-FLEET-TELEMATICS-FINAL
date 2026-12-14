# Engineering Guide: RBAC, Multi-Tenant Registration & Traccar Sync

**Platform:** A-Telematics Fleet AI Platform | **Date:** December 8, 2026

## 1. Role-Based Access Control (RBAC) Matrix
| Role | Auth Source | Fleet Scope | Capabilities |
| :--- | :--- | :--- | :--- |
| ADMIN | .env (ADMIN_UI_EMAIL) | None (All 103,303+ vehicles) | Full platform admin, global FDB/IMEI access |
| MANAGER (Assigned) | business.portal_users | assigned_device_ids list | Full control over assigned vehicles & modules |
| MANAGER (New) | portal_users + tc_users | [] (0 vehicles on signup) | Clean slate; new vehicles auto-link |
| DRIVER | business.driver (JWT) | Single assigned vehicle | Mobile app jobs, DVIR inspections, chat |

## 2. Option B Registration & Traccar Permission Sync
1. POST /api/auth/register creates Traccar user (deviceLimit=-1) + business.portal_users row with Saga rollback.
2. get_scoped_device_ids() isolates Live Map, KPIs, RTA, Fuel, Eco-Fleet, Alerts, Geofences, Coaching, Maintenance, Planner.
3. POST /api/v1/vehicles calls bind_device_to_current_user() -> updates assigned_device_ids + Traccar POST /api/permissions.

## 3. Modified Files & Protected Account
- Core & Auth: app/services/traccar_client.py, app/core/admin_ui.py, app/api/admin_ui.py
- Scoped Services: live_vehicles.py, analytics_summary.py, rta.py, fuel_intel.py, eco_fleet.py, alerts_engine.py, geofence_eta.py, coaching.py, maintenance.py, planner.py
- Frontend: static/index.html, static/script.js, static_landing/
- Protected Account: demo.manager@a-telematics.com (100 vehicles) untouched.
