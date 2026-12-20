# Review page design guidelines

The rules every part of `skills/worklog/assets/review.html` follows, and that any new feature must follow
too. [design.md](design.md) records why each choice was made; this file is the rulebook.

The page borrows component anatomy from Material 3 (snackbars, button emphasis) and
motion principles common to Material, Apple's HIG and Carbon. Where it departs from them,
the rule below says so.

## 1. Principles

1. **Nothing jumps.** Every change in layout or scroll position is animated, or it
   happens off screen where nobody sees it. If an element appears, disappears, grows,
   shrinks or moves on screen, it moves through the steps below.
2. **You stay where you are.** An action changes the page around what you were looking
   at, not your place in it. The page only takes you somewhere when nothing is left where
   you were (see 4.3).
3. **One thing at a time, in order.** Motions that depend on each other run one after
   another: leave, then close the gap, then open, then arrive. Motions that don't depend
   on each other run together (two days folding at once).
4. **Short and alike.** Every duration and easing comes from the `MOTION` constant. No
   numbers inline, no one-off timings.
5. **Reduced motion is honoured.** With `prefers-reduced-motion: reduce`, every change
   happens at once. `calm()` in JS and the `no-preference` media query in CSS guard all
   motion.
6. **Keyed, not rebuilt.** Prefer changing the one element that changed (like a keyed
   list in React) over `render()`. When a rebuild is unavoidable, `render()` keeps the
   rows on screen in place and FLIP-animates what moved.

## 2. Motion tokens (`MOTION`)

| Token | Value | Used for |
|---|---|---|
| `fadeOut` | 160ms | something leaving fades first |
| `fold` | 220ms | its space opening or closing |
| `fadeIn` | 160ms | something arriving fades in after its space opens; state colours |
| `slide` | 260ms | rows sliding after a rebuild; toasts and the error box entering |
| `appear` | 220ms | a new row after a rebuild; a renamed day heading |
| `pop` | 120ms | popups (tips, menus, popovers) entering |
| `flash` | 1200ms | the glow on a row you were taken to or that changed |
| `glideMin`/`glidePerPx`/`glideMax` | 250ms + 0.12ms/px, at most 650ms | every scroll the page makes |
| `msgShow` / `toastShow` | 4s / 8s | how long a toast stays (8s when it has actions) |
| `msgFade` | 300ms | the error box fading |

Easings: `foldEase` (standard, speeds up then settles) for space opening and closing;
`slideEase` (decelerate) for things arriving; `fadeEase` (ease-out) for opacity.

A day folds a bit longer when it's taller: `fold` + 0.1ms per pixel, capped at `glideMax`.

## 3. Motion patterns

Use these building blocks. Don't write new animation code when one of them fits.

| Pattern | Helper | Sequence |
|---|---|---|
| Element leaves | `foldOut(el)` | fade out in place, then fold its box shut; what's below slides up |
| Element arrives | `foldIn(el)` | box shut, glide it into view if needed, fold open, then fade in |
| Arrives only if seen | `settleIn(el)` | `foldIn` when on screen; off screen it's simply there |
| Scroll | `glideTo(y)`, `reveal(el, h)` | eased, timed by distance, stops when the user scrolls |
| Day opens or closes | `setDayOpen(day, open)` | height eases between heading-only and full |
| Several days fold | `foldDays(changes, anchor)` | all at once; `anchor` holds still on screen |
| Rebuild | `render()` | anchor restore + FLIP: moved rows slide, new rows appear |
| Take me to a row | `showRow(r)` | fold the open day shut (one-day mode), glide, unfold, glide, glow |
| Popup | CSS `tip-in` | fade and rise 2px in `pop`; leaves at once |
| State colour | CSS transition | border, background and text colours cross-fade in `fadeIn` |

Rules for scrolls:
- Only `glideTo` scrolls the page. Native `scrollIntoView({behavior: "smooth"})` can't be
  timed or capped, so it isn't used for page scrolls (menus scrolling inside themselves
  are fine).
- Before closing something you're scrolled down into, glide to its top first, so it folds
  up under you rather than out of view.
- While space changes above what you're looking at, hold that element still by scrolling
  with it (`foldDays`' anchor).

## 4. Behaviours

### 4.1 Rows
- **Add:** the row folds in at its time-ordered place and the hours field gets focus.
- **Delete:** the row folds out; the rows below close the gap; focus goes to the
  neighbour's ✕. Nothing is rebuilt.
- **Change team:** the row rebuilds in place and glows (its colour and tag list change).
- **Move to another day:** see 4.3.

- **Change hours:** the row's clock time and its timeline block follow as you type (the
  end time moves by the change); the clock text's tooltip keeps what the notes said.

### 4.2 Days
- **Click a heading** (or press Enter or Space on it): the day folds open or shut. In
  one-day mode, opening one folds the open one shut at the same time, and the clicked
  heading holds still.
- **"Show all days" / "One day at a time":** all days fold at once, and the day you're
  reading holds still. One-day mode keeps the open day on screen.
- **A new day** folds in. **An emptied day** folds out.
- **Deleting a day's last row** folds the day out. In one-day mode the next day (or the
  previous one, at the end) folds open in its place: the page is never left with every
  day shut.
- **Renaming in place:** moving a day's only row to a new date that sorts into the same
  place keeps the block; only the heading fades to the new date.

### 4.3 Moving a row between days
- **Rows stay behind in the source day:** you stay put. The row folds out, lands in its
  day (animated only if on screen), and a toast offers Show and Undo.
- **The source day empties:** it folds away, then the page takes you to the row, as Show
  would. Undo follows the same rule.

### 4.4 Taking you to a row
Show, a timeline block, and an emptied source day all use `showRow`: in one-day mode the
open day folds shut first, then glide to the row's day, unfold it, glide the row to the
middle, and glow (a timeline block focuses the description instead of glowing).

## 5. Components

### Buttons
- **Primary** (filled accent): the one main action of a surface (Finalize). At most one
  per surface.
- **Secondary** (outlined): the other actions (Save draft, Send back).
- **Quiet** (text only, muted): low-stakes or leaving actions (Close review).
- **Danger** (filled, in the error colour): only in a confirmation, for an action that loses work.
- **Icon buttons** (✕) always have an `aria-label` and a tooltip.

### Toasts
- For every notice that isn't an error. They stack above the bottom bar, newest at the
  bottom, at most three; when a fourth arrives the oldest goes.
- Anatomy: text, then secondary actions (muted), then at most one primary action (accent,
  bold), then ✕. Everything sits on one 28px line, so it all lines up with the text's
  first line.
- The primary action is the one you'd lose by waiting (Undo), not a shortcut you could
  take anyway (Show).
- No status icons or dots that carry meaning by colour alone.
- A toast fades after `msgShow`, or `toastShow` with actions, and waits while the pointer
  or focus is on the stack. Toasts that end the review don't fade.
- One toast per subject: a newer toast about the same row replaces the older one.
  Departure from Material, which shows one snackbar at a time; this follows Atlassian
  flags and Carbon notifications.

### Errors
One box above the bar, in the error colour with a ⚠ icon. It stays until the next message replaces it. It slides in like
a toast and fades out.

### Confirmations
A popover above the button that asked (`ask()`), never the browser's `confirm()`.
- Title as a question, one or two sentences on what happens.
- Cancel has focus. Esc, a click outside, or the same button again cancels.
- The confirm button repeats the action's name ("Discard changes"), in danger style when
  work is lost.

### Popups and tooltips
- Tooltips replace native `title` tooltips, so they look the same everywhere and work on
  disabled buttons (through `.tipwrap`).
- Menus (team, tag), the duration picker, the feedback popover and confirmations enter
  with `pop`.

## 6. Colour and state

- **Colour is never the only signal.** There is always a word or an icon too ("2h short of 8h",
  "⚠ 1 row needs attention", a team's name in the legend).
- **Every pair that carries meaning works with and without colour blindness,** in both themes.
  Status colours are blue and orange, not green and red.
- **Accent (teal):** primary actions, links, focus.
- **Orange (`--err`):** errors and danger only. Always with a ⚠ icon, or a tinted
  background (the error box, an invalid field).
- **Blue (`--ok`):** success only ("Ready"). Always with a ✓ icon.
- **Amber (`--warn`):** "worth a second look", never blocks anything (a day outside
  the profile's `day_hours`). Plain text, no icon: amber and orange look alike to some people, so
  warnings and errors differ by icon and weight instead.
- **Team colours** come from six slots, `--team-1` to `--team-6`, given out in `teams.json` order.
  A seventh team starts again at the first. `colors` in `teams.json` overrides a team's slot. Rows,
  timeline blocks, the legend and the heading bar all use the same one; a row with no team, or an
  unknown one, is grey.
- Changing a slot means checking all six again, every pair and not just neighbours, on `#ffffff`
  and `#161c23`: OKLab ΔE at least 15 for full colour vision and 8 under simulated protan, deutan
  and tritan vision, and at least 10 from the accent, warning and error colours. Two or three slots
  per theme fall just under 3:1 contrast, which is why the names are always shown.
- The theme switch (Light, Dark, System) is instant: cross-fading every colour on the page
  would be slow and distracting.

### Hours by team
- Team totals come from each row's logged hours, never from the timeline, so the teams
  add up to the day total and overlapping rows each count.
- **Legend:** each team's name with its total in bold ink (`Acme 5h 20m`). Text
  is in text colours; only the swatch carries the team colour.
- **Heading bar:** a 120×6px bar under the day total, one segment per team in a fixed
  order (`teams.json` order, then no team), 2px of surface between segments,
  rounded ends. It shows on closed days too, so days compare at a glance. Exact numbers
  are in its tooltip and `aria-label`; changes ease the segment widths.
- The legend shortens "Acme - Development" to "Acme" unless another team would read the same.

### Fields and limits
- The page has no settings of its own. Limits, day hours, colours and which fields exist come from
  `/api/state`, which reads the person's data folder.
- Without a team column, the team field, legend and heading bar go away and every tag is offered.
  Without a tag column, the tag field goes away. The description takes the space.

## 7. Accessibility

- Everything reachable by keyboard; Enter and Space behave like clicks.
- Focus moves with the action (to the new row's hours, to the neighbour's ✕, to the next
  day's heading) and never gets lost on a removed element.
- Toasts use `role="status"`, errors `role="alert"`, confirmations `role="alertdialog"`.
- Reduced motion: see principle 5.

## 8. Checklist for a new feature

1. What appears, disappears, moves or resizes? Each one uses a pattern from section 3.
2. Does the user stay where they were? If nothing is left there, take them somewhere
   with `showRow` or by opening a neighbour.
3. New timings go into `MOTION`, with a comment saying what they're for.
4. Awaited animations use `.finished.catch(() => {})`.
5. Check with reduced motion on: everything still works, with no motion.
6. Verify in the browser by logging positions each animation frame; look for any frame
   where something jumps.
7. Add a line to `docs/design.md` saying why.
