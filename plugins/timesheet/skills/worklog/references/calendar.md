# Calendar events

Read this when a calendar connector is available. If none is connected, offer it once and carry on
without it.

## Events replace the notes for the same time

List the range's events (from FROM 00:00 to the day after TO). Skip declined and all-day events.

- An event in a slot replaces the notes' entry for it: use the event's exact title and set
  `"calendar": true`. A calendar row may be longer than the maximum row size.
- For the time, take whichever is longer: the event's start to end, or the notes' ranges. Say in
  the summary when the notes' time won.
- An entry that only partly overlaps a different event keeps its minutes outside the event.
- When two accepted events share a slot, keep the one the notes confirm and tell the user about
  the other.
- An event with no entry in the notes becomes a task with an empty team, for the user to keep or
  delete.

**Vague titles.** When someone else's event says little ("Sync", "Quick call"), give the row a
descriptive title instead, from the notes: the ticket key and topic, or the topic and members. Keep
`"calendar": true` and the event's time. Never rename an event someone else organized: a guest's
rename stays on their own copy, and the organizer's emails everyone. If the user wants the better
title on their calendar too, offer a private copy in the same question as below: same time, new
title, no guests, shown as free, no notifications. For a recurring event, suggest **Remember for
next time** on the page.

## Meetings that have no event

An entry with other people in it (a catch-up, call, pairing, planning "with X") and no event can get
one, so that everyone involved can log it too.

- **Title:** the ticket key and a brief topic (`ABC-123: Autocomplete debugging`), or a brief title
  and first names (`Trip planning – Sam, Alex`). The log only gets the title, so make it say what
  happened and with whom.
- **Time:** the notes' ranges, one event per range.
- **Guests:** look each name up in `people.json` first. `ambiguous` means ask which one. For a name
  that isn't there, search past events' attendees; ask if it matches more than one person, or none.
  Save every answer and every single match, so no one is asked about twice.
- Skip one-way contact (messages, posts in a channel) and people with no known address.

**Always confirm first, every run.** Creating an event emails its guests. Ask one question that
lists each proposed event (title, date, time, guests), each selectable, plus "create none". A general
instruction, or a yes from an earlier run, doesn't count. Create only the ones picked, notifying the
guests and without a video link, then use each title as that row's description with
`"calendar": true`. If the user picks none, leave the rows as they are.

As a second check, Claude Code also asks before a connector's `create_event`, `update_event` or
`delete_event` runs. Connectors with other tool names, and other agents, don't have that check, so the
question above is the real safeguard.
