# Fleet Compliance, Fitness, M-Tag & E-Challan Guide (`app/api/rta.py`)
**Updated:** November 30, 2026 | **Fleet Scale:** 103,301 Vehicles | **Modes:** Pakistan (`PK`) & UAE (`UAE`)

---

## 1. What This Module Does (In Simple English)
The **Compliance & Tolls** module protects your commercial fleet from road impounds, expired legal paperwork, unmonitored toll deductions, and unpaid traffic fines:
- **Legal Document & Fitness Tracking:** Tracks **Excise Token Tax**, **MVE Fitness Certificates**, **Route Permits**, **Commercial Insurance**, and **Driver LTV/HTV Licenses** (plus **UAE RTA Mulkiya, Passing & Salik** when toggled to `UAE`).
- **Automatic 30-Day Expiry Warnings:** Automatically calculates remaining days (`days_left`) and flags every document as **Valid** (Green), **Expiring Soon <= 30 Days** (Amber), or **Expired** (Red).
- **1-Click Dispatch to Workshop:** Clicking **Send to Workshop** on any vehicle's expiring Fitness Certificate or Token Tax creates a traceable `Pending` Work Order in `business.work_orders` (with built-in duplicate prevention) so mechanics prepare the truck before inspection.
- **M-Tag / Motorway Toll Ledger:** Logs M-Tag toll deductions (`Rs.`), toll plaza names, corridors (`M-2`, `M-9`, `M-1`), and remaining card balances.
- **Safe City & Motorway E-Challans:** Tracks **PSCA Safe City**, **NHMP Motorway**, and **Sindh Traffic Police** fines, calculates unpaid liability totals, and lets staff mark challans **Paid** with 1 click.

---

## 2. How to Use It (Step-by-Step)
1. **Open the Module:** Click **Compliance & Tolls** in the left navigation sidebar (directly under **Workshop**).
2. **Select Country Mode:** Choose **Pakistan (PK)** (`Rs.`) or **UAE (RTA)** (`AED`) at the top right.
3. **Add a Compliance Document:**
   - Stay on the **Compliance & Fitness** tab and click **+ Add Record**.
   - Search or select a vehicle from your live **103,301-vehicle** registry, pick the document type, enter the document number, authority (e.g., *Sindh Excise*, *MVE Karachi*, *NHMP*), and **Expiry Date**, then click **Save Record**.
4. **Send Expiring Vehicles to Workshop:** Click **Send to Workshop** on any vehicle row to create a `WO-...` ticket in the Workshop Kanban.
5. **Log M-Tag Tolls or E-Challans:** Switch to **M-Tag Tolls** or **E-Challans & Fines**, click **+ Add Record**, and save. Use **Mark Paid** to settle fines or **Export CSV** to download an Excel-ready audit report.

---

## 3. Technical Architecture & Database Schema
- **Backend Router:** `app/api/rta.py` (registered in `app/main.py` under prefix `/api/rta`, protected by `require_portal_session`).
- **Frontend Module:** `static/js/rta.js` rendered inside `#view-rta` (`static/index.html`).
- **Database Tables (`business` schema — auto-created safely on first request):**
  - `business.compliance_documents` — Stores `entity_type`, `device_id`, `driver_id`, `plate_or_name`, `region_mode` (`PK`/`UAE`), `doc_type`, `doc_number`, `authority`, `issue_date`, `expiry_date`, `fee_amount`, `notes`.
  - `business.mtag_transactions` — Stores `device_id`, `vehicle_name`, `mtag_id`, `plaza_name`, `corridor`, `amount`, `balance_after`, `tx_time`.
  - `business.echallans` — Stores `device_id`, `vehicle_name`, `challan_no`, `authority`, `violation_type`, `location`, `fine_amount`, `status` (`Unpaid`/`Paid`), `issued_at`, `paid_at`.

---

## 4. API Endpoints Reference (`/api/rta`)

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/rta/options?q=` | Searches across all 103,301 vehicles in `public.tc_devices` (top 50) + drivers in `business.driver`. |
| `GET` | `/api/rta/summary?region=PK` | Returns KPI totals (`valid_docs`, `expiring_30d`, `expired_docs`, `mtag_spend`, `unpaid_challans`) plus full lists. |
| `POST` | `/api/rta/documents` | Creates a new vehicle or driver compliance document. |
| `DELETE` | `/api/rta/documents/{doc_id}` | Deletes a compliance document record. |
| `POST` | `/api/rta/dispatch-workshop/{doc_id}` | Creates a `Pending` `Compliance` Work Order in `business.work_orders` (prevents duplicates). |
| `POST` | `/api/rta/mtag` | Logs an M-Tag / Salik toll transaction. |
| `POST` | `/api/rta/echallans` | Records a new traffic e-challan fine. |
| `PATCH` | `/api/rta/echallans/{challan_id}/pay` | Marks an e-challan as `Paid` with timestamp. |
