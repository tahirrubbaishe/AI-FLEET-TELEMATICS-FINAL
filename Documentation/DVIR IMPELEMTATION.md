📱 Driver App Integration Document — AI Telematics
Date: 19-Nov-2026
Module: Driver App (React Native) ↔ Backend (FastAPI) ↔ Admin Portal

1. Overview (Recent Implementations)
Over the last two days, we have successfully connected the DVIR (Driver Vehicle Inspection Report) and Workshop Workflow between the Mobile App, Backend, and Admin Portal.

The Core Logic:
When a driver submits an inspection via the Mobile App, the backend saves it. If any item in the checklist fails, the backend will automatically generate a Work Order in the Admin Portal's Workshop module so the mechanics can repair the vehicle.

2. Authentication & Security
Rule: All API requests must include the Authorization: Bearer <TOKEN> header.

Security: The backend strictly extracts the driver's identity from the Token. You do NOT need to send driver_id in the request body (if sent, it will be ignored).

3. API Endpoints (For Mobile App)
🟢 A. Main Endpoint: Submit DVIR
This is the primary endpoint for the Driver App to submit pre-trip or post-trip inspections.

URL: POST /api/maintenance/dvir

Headers: Authorization: Bearer <TOKEN>, Content-Type: application/json

Request Body (JSON):

json
{
  "vehicle_id": 12,                              
  "type": "pre",                                 
  "odometer": 45000,                             
  "odometer_photo": "data:image/jpeg;base64,...", 
  "checklist": [
    { "id": "1", "label": "Tires & Wheels", "status": "pass", "notes": "" },
    { "id": "2", "label": "Brakes", "status": "fail", "notes": "Squeaking sound" }
  ],
  "signature_url": "data:image/png;base64,iVBOR..." 
}
Response (Success - 200 OK):

json
{
  "success": true,
  "dvir_id": 123,
  "result": "fail", 
  "work_order_id": 456, 
  "defects": ["Brakes"] 
}
(Note: If all items pass, result will be "pass" and work_order_id will be null).

Validation Errors (400/413): If a field is missing, status is invalid, or the signature is too large, the backend returns {"detail": "Error Message"}.

🔵 B. Fetch Assigned Jobs
Allows the driver to see their current workshop jobs.

URL: GET /api/maintenance/driver/jobs?driver_name=Tahira D

Response:

json
{
  "jobs": [
    {
      "id": "WO-10",
      "job_id": 10,
      "vehicle_name": "ABC-123",
      "type": "Oil Change",
      "status": "Pending",
      "priority": "Medium"
    }
  ]
}
🟡 C. Workshop Pre/Post Inspection (Legacy Endpoints)
These endpoints already exist for the Workshop Module. If the Mobile App is currently using them, they will continue to work:

POST /api/maintenance/driver/jobs/{id}/pre-inspection

POST /api/maintenance/driver/jobs/{id}/check-in

POST /api/maintenance/driver/jobs/{id}/post-inspection

4. Workflow & Business Logic
Start of Day: Driver logs into the Mobile App (Token generated).

DVIR Pre-Trip: Driver inspects the vehicle and submits via POST /api/maintenance/dvir (type: "pre").

Auto-Work-Order (Magic):

If any item is marked fail, the Backend automatically creates a Work Order in the Admin Portal.

The Work Order title will be "Pre-Trip DVIR Defect - Brakes" (listing the failed items).

DVIR Post-Trip: At the end of the shift, the driver submits another DVIR (type: "post").

5. ⚠️ Important Caveats & Limitations (Must Read)
Signature Size Limit: The signature base64 image is capped at 2,000,000 characters (approx 1.5 MB). Exceeding this will return a 413 Payload Too Large error.

Odometer Photo: The client is currently sending a local URI (file:///...). The backend cannot fetch this. It is treated as optional and will not crash the submission, but the data is useless. The Mobile App needs to switch to sending Base64 or use a multipart upload endpoint.

Vehicle ID: The vehicle_id must be the Traccar Device ID (retrieved from the live_vehicles API), not the Registry ID.

Error Handling: Error responses will always have the message inside response.data.detail as a string. The App should catch and display this.

6. Next Steps for Mobile App Developer
Integrate the DVIR form UI (Pass/Fail buttons for the checklist) and a Signature Pad.

Handle the API response: If result: "fail", show a notification to the driver: "Defect reported. Work Order automatically created for repairs."

Start converting the Odometer photo to Base64 before sending so the backend can store it properly.