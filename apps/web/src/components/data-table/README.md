# Management table components

Adapted from [satnaing/shadcn-admin](https://github.com/satnaing/shadcn-admin),
commit `e16c87f213a5ba5e45964e9b67c792105ec74d26` (MIT; see LICENSE).

`bulk-actions.tsx` reuses the selection toolbar and keyboard behavior. Its actions
sit immediately above the table and remain sticky while scrolling the list,
instead of floating at the bottom of the viewport. Checkbox columns remain
visible by default, following the upstream pattern. The
administrator table follows the upstream TasksTable, view-options, pagination,
and row-action composition, adapted to the platform's server-side filters and
fixed 50-row pagination. Selection admits finished root tasks or undeleted agents;
archived agent rows are read-only. Task and agent deletion share one confirmation
dialog and retain selection on cancellation or failure. Agent name cells contain
only names; description, identity and publication details stay in the editor.
Sorting is
not offered because the current API owns ordering. Existing Radix/shadcn tokens
and centered management columns remain in use. Shared theme tokens follow the
neutral surfaces and rounded controls of the ChatGPT web reference. Surface
dividers, input surfaces, and higher-contrast checkbox outlines have separate
roles in both light and dark modes; checkbox visibility does not depend on the
subtle panel-divider token.
