# API & Database Reference

## 1. Database (PostgreSQL)
### `business.vehicle_registry` Table
- `id` (PK)
- `registration` (String, Unique) - Vehicle Name/Plate
- `traccar_device_id` (Int, Nullable) - Traccar Link
- `vin` (String, Nullable)
- `make` (String, Nullable)
- `model` (String, Nullable)
- `year` (Int, Nullable)
- `status` (String) - 'active' / 'inactive'

## 2. Backend API Endpoints (FastAPI)

### Auth
- `POST /api/auth/login` - Admin Login
- `POST /api/v1/auth/register` - Driver Registration

### Vehicles
- `GET /api/v1/vehicles/live` - Fetch live data (Merge DB + Traccar)
- `GET /api/v1/vehicles` - Fetch registry list
- `POST /api/v1/vehicles` - Add new vehicle
- `PATCH /api/v1/vehicles/{id}` - Update vehicle details
- `GET /api/v1/vehicles/{id}/intel` - Get detailed intelligence
- `GET /api/v1/vehicles/positions` - Get historical GPS (Trip Playback)

### Analytics & Alerts
- `GET /api/analytics/summary` - Dashboard KPIs
- `GET /api/fleet/fdb/alerts/unread-count` - Alert bell badge

## 3. External APIs
- **Traccar API:** `http://202.141.246.12:8082/api/` (Devices, Positions, Reports)
- **NHTSA VIN Decoder:** `https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{VIN}?format=json` (Free)