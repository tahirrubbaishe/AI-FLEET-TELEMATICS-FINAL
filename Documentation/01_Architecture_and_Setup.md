# System Architecture & Setup Guide

## 1. Tech Stack
- **Backend:** FastAPI (Python), SQLAlchemy (ORM), PostgreSQL
- **Frontend (Web):** Vanilla HTML/CSS/JavaScript (Modularized)
- **Mobile App:** React Native (Expo)
- **GPS Engine:** Traccar (Self-hosted)
- **Reverse Proxy:** Caddy

## 2. Port Mapping
- **3001:** FastAPI Backend (Internal)
- **8000:** Caddy Reverse Proxy (Exposes Frontend & API)
- **8082:** Traccar Server (GPS Data)
- **5055:** Traccar OsmAnd Listener (For Driver App GPS forwarding)

## 3. Directory Structure
- `app/`: FastAPI Backend code.
  - `api/`: All route controllers (admin_ui.py, driver.py, auth.py).
  - `models/`: Database models.
  - `services/`: Traccar API clients, Business logic.
- `static/`: Admin Web Portal.
  - `js/`: Modular JavaScript files (core.js, map.js, vehicles.js, etc.).
  - `index.html`: Main SPA HTML shell.
- `static_landing/`: React Landing Page.
- `Documentation/`: Project guides.

## 4. How to Run the Backend
1. Open CMD.
2. Navigate to project folder: `cd C:\Users\Administrator\Downloads\RAG BASED CHATBOT\Fleet-AI-Chatbot-NEW`
3. Activate Virtual Environment: `venv\Scripts\activate`
4. Start Server: `python -m uvicorn app.main:app --host 0.0.0.0 --port 3001 --reload`

## 5. How to Restart Caddy
- Edit `Caddyfile` if routes change.
- Stop Caddy: `Ctrl + C` in the Caddy terminal.
- Start Caddy: `caddy run` or `caddy start`