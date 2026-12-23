# atowm

## PR presentation

- Crisply explain what changed, why, how it works and how to use it.
- Call out user-visible changes.
- For visual changes, include fresh before-and-after screenshots covering the
  significant states. Store images on `pr-assets`.
- Keep screenshots, prototypes and one-off benchmarks off the implementation
  branch.

## Tests and docs

- Add tests only when they catch meaningful regressions. Skip trivial
  assertions and duplicate coverage.
- Preserve each document’s focus. Rewrite, consolidate or cut existing text
  so the whole document reads as a coherent guide to current behaviour.

## Git and PRs

- Check for overlapping PRs. Start from current `main` or the relevant parent
  branch. Split independent changes into focused PRs and stack dependent ones.
- Group commits logically. Remove incidental changes before review.
- Before merging, catch up with upstream changes and review the combined
  result for consistency. When authorized, merge in dependency order, then
  settle the T3 thread on success.

## Desktop UI

- Inspect the closest existing UI first. Match its layout, visual hierarchy,
  density, placement and interaction patterns. Reuse shared widgets and styles.
- For substantial new UI, show two or three distinct prototypes in T3 and let
  the user choose before finalizing.
- Keep the generated palette at the core of the UI. Use it for all UI colours.
  Extend it only with reusable colour roles. Avoid case-specific entries.
- Match padding on each edge, margins, gaps between controls and sections,
  row heights, control and glyph sizes, and minimum and maximum widths.
  Align headers, content and footers to the same edges.
- Match how the closest existing UI adapts as available space and display
  scale change. Use the same breakpoints and preserve the order in which
  elements shrink, wrap, move or disappear.
- Follow the shared type scale, font weights, baselines and line spacing.
  Keep the same line spacing in stacked labels and wrapped text.
- Match borders, bevels, shadows and transitions across hover, focus, pressed,
  selected and disabled states.
- Keep action button labels fixed except for paired actions such as Pin and
  Unpin. Show progress and errors separately. Reserve action footers for
  shortcuts and buttons.
- Keep keyboard navigation, focus, shortcut hints, dismissal, scrolling and
  pagination consistent across dialogs and lists.
- Check the running desktop at narrow widths and fractional scales. Resize
  in both directions through each breakpoint. Verify empty and crowded
  layouts, long labels, wrapping, line limits and ellipses.

## CLI (`atowm` and `atowmctl`)

- Share parsers for common commands. Support `--` before
  free-form text and forwarded commands. Preserve argument boundaries.
- Keep action commands silent on success unless their result is useful to
  callers. Write only the command’s result to stdout. Leave stdout empty
  on failure.
- On success, exit 0. Keep `atowmctl` hooks silent. `atowm status` prints
  one JSON line.
- Write diagnostics and errors to stderr as JSON Lines. Each error must
  include an `error` message and preserve `outcome` when available.
  Exit 1 for runtime errors and 2 for usage errors.
- For new or changed commands, show exact stdout, stderr and exit codes for
  success and failure in the PR.

## System integration

- Track system state centrally and asynchronously. Prefer events. Opening a
  dialog should read existing state without starting a poll.
- Distinguish unknown, unavailable and failed states. Use notifications for
  transient errors.
- Keep NixOS options declarative and consistent with existing groupings.
- Run strict ShellCheck on changed scripts without suppressions.
- Test remote operations across disconnects and reconnects. Ensure retries
  cannot duplicate effects.
