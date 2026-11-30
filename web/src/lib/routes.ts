// The routes. `key` is the second key of the `g` then <key> shortcut. `/` is the Dashboard (the home route); the live incident view is
// the Console at /console. Deep links keep working: query strings such as ?snapshot= and ?run= are read by whichever page they land on.
export const ROUTES = [
  { href: "/", label: "Dashboard", key: "h" },
  { href: "/console", label: "Console", key: "c" },
  { href: "/trace", label: "Trace chain", key: "t" },
  { href: "/gate", label: "Decisions and approvals", key: "d" },
  { href: "/safety", label: "Safety state", key: "s" },
  { href: "/report", label: "Report", key: "r" },
] as const;

/** Title for a route, used by each page's metadata (the layout adds " · NightShift"). */
export const titleFor = (href: (typeof ROUTES)[number]["href"]) => ROUTES.find((r) => r.href === href)!.label;
