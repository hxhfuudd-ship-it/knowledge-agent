# Sidebar Section Collapse Design

## Goal

Make the `项目` and `最近` sidebar sections behave like ChatGPT's collapsible groups without changing Project, Thread, or backend behavior.

## Interaction

- `项目` and `最近` are independently collapsible and start expanded.
- Each heading exposes one button containing the label and a chevron immediately after it.
- Clicking the heading button toggles its section. The chevron points down while expanded and right while collapsed.
- The existing `打开项目文件夹` action remains a separate button on the right side of the Project heading.
- Per-Project expansion remains independent and unchanged.
- A search temporarily reveals both matching sections and their matching content. Clearing search restores the user's prior section state.
- Selecting an item does not unexpectedly rewrite the user's section preference. A currently visible active item remains usable until its section is explicitly collapsed.
- Section state is local UI state only and is not persisted across application restarts.

## Structure

`Sidebar` owns two booleans: `projectsSectionExpanded` and `recentSectionExpanded`. Rendered visibility is derived from those preferences plus whether a non-empty search query is active. No new component, context, storage layer, or backend contract is introduced.

The shared heading styling gains a compact label button and rotating chevron. The existing add-folder button keeps its current position, hover state, disabled state, and callback.

## Accessibility

- Heading buttons use `aria-expanded` and `aria-controls`.
- Content containers have stable IDs referenced by their headings.
- Buttons remain keyboard operable through native button behavior.
- Collapsed content is removed from the accessibility tree rather than visually hidden only.

## Verification

- A component test toggles the Project section and confirms Project rows disappear and return.
- A component test toggles Recent independently from Projects.
- A search test confirms matching content appears while its saved section preference remains collapsed after search is cleared.
- The existing folder action and per-Project expansion tests continue to pass.
- Run the Sidebar test file, the complete frontend test suite, and the production build.

## Non-goals

- Persisting collapse state.
- Changing Project row layout or per-Project expansion.
- Changing mobile sidebar behavior, Project scanning, or backend APIs.
