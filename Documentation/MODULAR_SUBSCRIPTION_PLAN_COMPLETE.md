# A-Telematics Fleet AI — Complete Modular Subscription & Upgrade Documentation
**Version:** 1.0 | **Date:** 4 Dec 2026 | **Project:** `Fleet-AI-Chatbot-NEW`

## 1. Executive Overview
The platform uses an à la carte SaaS model where tenants start on the Free (`core`) tier and add operational, compliance, or AI modules individually or via preset bundles, with monthly billing calculated as the sum of active module prices.

## 2. Module Catalog & Pricing Matrix (PKR / Month)
The system supports 10 modules across Free, Pro, Enterprise, and Advanced tiers (ranging from `core` at 0 PKR to `compliance` at 3,000 PKR and `ai_copilot` at 2,500 PKR), backed by route guards like `require_module("workshop")`. Preset bundles include Starter Free (0 PKR), Pro All (7,000 PKR), Enterprise All (14,000 PKR), and Full Platform (16,000 PKR).

## 3. PostgreSQL Database Tables (`business` schema)
* **`business.modules`**: Master catalog of available modules and pricing.
* **`business.tenant_modules`**: Tracks active, pending, or cancelled tenant subscriptions.
* **`business.upgrade_prompts`**: Manages smart upgrade nudges and dismissal states.

## 4. Backend API Endpoints (`app/api/subscription.py` & `app/core/module_guard.py`)
Provides REST endpoints for public pricing catalogs, active subscription tracking, module activation/cancellation, payment intent recording (Bank Transfer, JazzCash/EasyPaisa, Stripe), and super-admin prompt/price management.

## 5. Implemented Files Across Codebase
* **Backend Core & API:** Includes `app/core/module_guard.py` with FastAPI dependency checks (`HTTP 403`) and `app/api/subscription.py`.
* **Admin & User Portal (`static/`):** Features `static/js/subscription.js` for padlock UI, upgrade modals, and usage tracking, alongside `static/index.html` and `static/design-system.css`.
* **Public Landing Page (`static_landing/`):** React components (`PricingBuilder.tsx`, `app/page.tsx`) synced with public catalog APIs and checkout handoffs.

## 6. Operations & Rebuild Commands
* **Rebuild Landing Page & Sync to FastAPI:** Build Next.js landing page and copy output into `static_landing/`.
* **Restart Backend (`:3001`):** Locate PID via `netstat`, kill task, and start Uvicorn background process on port `3001`.
