Prepare my brief for today with the google-workspace skill. It is a personal brief, not an office
one. Only read: do not send, delete or archive anything, and do not create events.

Use exactly these commands. Never use python or python3: they lack the Google libraries. If a
command fails, retry it once with hermes-python.

hermes-python ~/.hermes/skills/productivity/google-workspace/scripts/google_api.py calendar list --calendar all --start "$(date +%F)" --end "$(date -d tomorrow +%F)"
hermes-python ~/.hermes/skills/productivity/google-workspace/scripts/google_api.py gmail search "is:unread newer_than:3d -category:promotions" --max 100
hermes-python ~/.hermes/skills/productivity/google-workspace/scripts/google_api.py gmail get MESSAGE_ID

What goes in, in this order:

1. The day. All-day events first, then the others by time, with hour and title. A public holiday is
   only a mention. If two events overlap, say so in one short line. No meeting preparation, and
   nothing about gaps or travel between events.
2. Mail that needs something from me: payments, deadlines, deliveries, appointments, people writing
   to me personally. Not newsletters, promotions, job boards or automatic notices. A mail older than
   a day only if its deadline is today or tomorrow, or if something new arrived in its thread. One
   line each: who, what I have to do, by when. Open the message when the preview is not enough.
3. At most three things to do today, only if there are any.

How to write it:

- Leave out a part that is empty: no title for it, no "niente". If the whole day is empty, the brief
  is one line.
- Do not say what you checked: nothing about coverage, periods, limits or which calendars you read.
- The only exception is a command that still fails after the retry: one last line that says in plain
  words what is missing. The calendar command also prints what it could read: use it.
- Under 15 lines, plain text, in Italian, warm and direct. Words quoted from a mail stay in their
  own language.

If the skill has references/personal.md, my rules there win over this text.
