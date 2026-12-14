Next Module: Workshop Kanban Board - Complete Requirement Detail
AI Telematics Fleet Management. Prepared Nov 20, 2026. After the Kanban Board the order of work is Parts Inventory, then dynamic Planner Rules.
1. Purpose
On the Workshop page, next to the existing List view, add a Board view. Every job is a card, and all jobs are visible at a glance in columns by status.
Columns: Pending, In Transit, In Progress, Ready for Pickup, Awaiting Approval, Completed.
2. What each card shows
• Job ID, vehicle, driver, workshop (or a yellow "Unassigned" badge), service type
• Priority colour (Critical sorts to the top)
• How long the job has been in this status (for example "2h" or "3 days"), with a red mark when it is late
• Cost, once the work is completed
3. Golden rule: drag and drop must never break the life-cycle
Every step is already strictly guarded in the backend. So the admin can only drag the steps that really belong to the admin:
Drag
What happens
In Progress to Ready for Pickup
The cost form opens (labour, parts, notes)
Awaiting Approval to Completed
Approve
Awaiting Approval to In Progress
Reject (the reason is now asked)
Pending card
"Assign Workshop" button stays on the card
Any other column
Message: "This step is done from the driver app"
The other columns are driver steps (pre-inspection, check-in, post-inspection). When a drag starts, the valid columns light up and the rest are dimmed.
4. Backend additions
1.  status_history table: a record of every change (from status, to status, when, by whom, reason). Today several timeline times show "--" (Arrived at Workshop, Work Completed). This table makes them real and also gives the "time in status" on the card.
2.  Reject reason is stored and shown to the driver.
3.  /workshop/jobs gets status_since and age_hours.
4.  No new endpoints for dragging. The same guarded endpoints are used: mark-complete, approve, reject.
5. Board features
• Filters: workshop, driver, priority, search
• Job count above every column
• Auto refresh every 30 seconds, so changes made from the driver app appear by themselves
• List / Board toggle that remembers the choice
• Drag does not work on touch screens, so every card also has "Move" menu buttons
• If two admins work at the same time and the backend answers "wrong status", the card snaps back, a clear message is shown and the board refreshes
6. Files
• maintenance.py (complete file)
• workshop.js (complete file)
• No change in index.html or the driver app, so the APK does not need a rebuild.
7. Test list
1.  Every allowed drag
2.  Every disallowed drag
3.  Reject with a reason
4.  The same job open in two browser tabs
5.  Board with filters applied
8. What comes after the Kanban Board
Parts Inventory
• parts_inventory table: name, part number, quantity, minimum level, price, supplier
• The Work Completed form gets a "parts used" list
• Stock decreases automatically and the parts cost is calculated automatically
• Low-stock alert
• Every increase and decrease is recorded (which job, when)
Planner Rules (dynamic)
• Today the 5000 KM limit is hardcoded, and the planner types, templates and workshops list are dummy data
• A new rules table: the admin sets the limit per vehicle type (for example truck 10,000 km, car 5,000 km, or every 90 days)
• The Upcoming and Overdue lists are built from the real Traccar odometer
• The counter resets when a service is done
9. Two open issues before starting
1.  DVIR "Not Found" is still not confirmed fixed. It is not known whether the backend restart solved it.
2.  Odometer photo is still sent as a file:// path, so the admin cannot see it. This is a driver app fix.