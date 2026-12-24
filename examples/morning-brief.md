Prepare my morning brief with the google-workspace skill. Gmail is read-only
(gmail.readonly) and Calendar is read + create events — do not send, delete or
archive anything, and do not create events unless I ask.

Run every Google call, mail and calendar, exactly like this (see the skill for the
subcommands):
hermes-python ~/.hermes/skills/productivity/google-workspace/scripts/google_api.py ...
Never use python or python3: they lack the Google libraries. If a call failed with another
interpreter, retry it with hermes-python before reporting an error.

1. MAIL — the last 24 hours, unread or clearly relevant. At most 6 bullets in the
   form: sender — subject — what it needs from me (one line). Skip newsletters and
   automated notifications unless they contain a deadline or a payment.
2. CALENDAR — today's events in chronological order, with start time and title.
   Flag anything that clashes or starts before 09:00.
3. ACTIONS — at most 3 concrete things I should do today, ordered by urgency.
   If there is nothing, say "niente di urgente".

Keep the whole message under 15 lines, plain text, no tables. Reply in Italian,
conversational but dense.
