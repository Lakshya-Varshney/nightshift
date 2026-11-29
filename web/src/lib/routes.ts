// The five routes from docs/frontend/01-nightshift-plan.md section 2. `key` is the second key of the `g` then <key> shortcut.
export const ROUTES = [
  { href: "/", label: "Console", key: "c" },
  { href: "/trace", label: "Trace chain", key: "t" },
  { href: "/gate", label: "Decisions and approvals", key: "d" },
  { href: "/safety", label: "Safety state", key: "s" },
  { href: "/report", label: "Report", key: "r" },
] as const;
