# Morning Brief (Personal Gmail + Calendar)

Produce a concise, action-oriented morning brief from the user's personal Gmail and Google Calendar. Calendar is in scope: show the day's calendar items as an agenda. Look for meeting preparation, conflicts, or tight transitions only if `references/personal.md` or the user asks for it. Do not assume that email items should be added to Calendar; the user decides what needs attention after reviewing the brief and can then ask for calendar actions.

Load this reference for a morning brief or when the user asks what email needs attention. The main SKILL.md owns the commands; this reference owns the brief-composition procedure.

## Procedure

### 1. Resolve the day and mailbox window

Use the user's local timezone and an explicit half-open window `[day_start, next_day_start)` for the requested day. For the normal morning brief, inspect messages received during the current local day; include older threads only when a new message in the window changes the situation or a still-open item clearly needs action today. Do not re-scan a large backlog by default.

### 2. Fetch the day's calendar agenda

Retrieve the user's calendar events for the same local-day window and present them as a simple agenda. Label them as meetings, or analyze conflicts, travel gaps, or tight transitions, only if `references/personal.md` or the user asks for it. If there are no events, say so once. Mention calendar coverage or access failures plainly.

### 3. Fetch relevant Gmail threads

Search for messages in that window, then read the full threads for items that may require action. Skip routine promotions, newsletters, and noise unless they contain a meaningful deadline or request. Preserve enough context to tell whether the user owes a reply/action, someone else owes a response, or no action is needed.

### 4. Avoid repetitive carryover

Do not repeat the same unchanged email or follow-up in every day's brief. Surface newly received messages and material changes. Resurface an older item only if it has a deadline or consequence that now makes it actionable, or if the user explicitly asks for open items; label it as a carryover and say what changed or why it is due now. Do not mark an item complete or send a reply on the user's behalf without instruction.

### 5. Build the brief

Use this order:

1. Calendar agenda for the day
2. Emails needing attention, in priority order
3. Lower-priority messages worth knowing about, if any
4. Coverage or connector limitations

For each email needing attention, give the sender, subject or concise identifier, received date when not today, why it matters, and suggested next step. If nothing needs attention, say so plainly. State the day/window covered. Add meeting-preparation, conflict, or tight-transition sections only when that analysis was asked for.

### 6. Decide actions after the brief

The brief is for review and prioritization, not automatic action. Ask the user what they want to do with flagged items when the next step is unclear. Draft/send replies, create calendar events, or add tasks only on the user's explicit instruction. If the user asks to put an item on Calendar, clarify missing date/time/details as needed, create only the approved event, and read it back for verification. Never infer that email-related work should be placed on Calendar.

## Pitfalls

- Do not run a broad multi-day or all-unread scan for the routine morning brief.
- Do not repeat unchanged items day after day; carry them forward only when newly actionable or requested.
- Do meeting-preparation, conflict, or tight-transition analysis only if `references/personal.md` or the user asks for it.
- Do not create calendar events, tasks, or send email based only on a brief request.

## Verification

- [ ] The covered local day/window is clear and matches the requested brief.
- [ ] Calendar agenda is included; meeting/conflict/transition analysis only if it was asked for.
- [ ] Each included email has a concrete reason for attention or is clearly optional context.
- [ ] Unchanged items are not duplicated without a due-now reason.
- [ ] No mutation happened without an explicit user instruction; approved writes were read back.
