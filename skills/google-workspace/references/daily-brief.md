# Morning Brief (Gmail + Calendar)

A personal brief, not an office one: what the day holds, and the few things that need the user. Meeting preparation and analysis of gaps or travel between events are left out unless `references/personal.md` or the user asks for them. Where `references/personal.md` differs from this file, it wins.

Load this reference for a morning brief or when the user asks what email needs attention. The main SKILL.md owns the commands; this reference owns the brief-composition procedure.

## Procedure

### 1. Read the agenda

```bash
$GAPI calendar list --calendar all --start "$(date +%F)" --end "$(date -d tomorrow +%F)"
```

This is the whole day in every calendar the user sees, so there is nothing else to look up. For another day, use its date and the next one.

- All-day events first, then the others in time order, with hour and title.
- A public holiday is only a mention.
- When two events overlap, say so in one short line.

### 2. Read the mail

```bash
$GAPI gmail search "is:unread newer_than:3d -category:promotions" --max 100
```

Keep what needs something from the user: payments, deadlines, deliveries, appointments, and people writing personally. Leave out newsletters, promotions, job boards, and automatic notices. Open a message with `gmail get` when the preview does not say what is needed or by when.

### 3. Do not repeat yourself

A message older than a day goes in only if its deadline is today or tomorrow, or if something new arrived in its thread. When it does, say why now.

### 4. Write the brief

1. The day
2. Mail that needs the user, most urgent first: who, what to do, by when, one line each
3. At most three things to do today, only if there are any

- Leave out an empty part altogether, title included; never write that there is nothing in it. A day with nothing at all is one line.
- Do not describe the reading: no line about coverage, periods, limits, or which calendars were read.
- The only exception is a command that failed again after one retry with `hermes-python`: one last line says in plain words what is missing. `calendar list` still prints the calendars it could read and names the other one on standard error: use both.
- Under 15 lines of plain text, in the user's language, warm and direct. Words quoted from a mail stay in their own language.

### 5. Act only when asked

The brief is for reading, not a permission to act. Create events or tasks only on the user's explicit instruction: ask for the missing date or time, create only what was approved, and read it back. Never infer that something in a mail belongs on the calendar.

## Pitfalls

- Do not scan further back than the search above for a routine brief.
- Do not present an overlap as a problem to solve: one line, and the user decides.
- Do not report a failure that the retry solved, and do not hide one that it did not.

## Verification

- [ ] Every mail in the brief says what the user has to do; none is there only because it is unread.
- [ ] No empty part, no sentence about how the brief was made.
- [ ] A command that really failed has its one line at the end.
- [ ] Nothing was created or changed without an explicit instruction.
