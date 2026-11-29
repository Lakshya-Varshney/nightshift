"use client";
// Ctrl+K palette (shadcn Command). Navigation only: it can open a route, an incident or a run, and can never change state.
import { useRouter } from "next/navigation";
import { useMemo } from "react";
import { Command, CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { ROUTES } from "@/lib/routes";
import { useData, useUi } from "@/lib/store";

export function CommandPalette() {
  const router = useRouter();
  const open = useUi((s) => s.paletteOpen);
  const setOpen = useUi((s) => s.setPaletteOpen);
  const incident = useData((s) => s.snapshot?.incident);
  const events = useData((s) => s.events);

  const runs = useMemo(() => [...new Set(events.map((e) => e.run_id))].reverse(), [events]);
  const go = (href: string) => {
    setOpen(false);
    router.push(href);
  };

  return (
    <CommandDialog open={open} onOpenChange={setOpen} title="Command palette" description="Jump to a screen, an incident or a run">
      <Command>
        <CommandInput placeholder="Jump to a screen, incident or run" data-testid="palette-input" />
        <CommandList>
          <CommandEmpty>no match</CommandEmpty>
          <CommandGroup heading="Screens">
            {ROUTES.map((r) => (
              <CommandItem key={r.href} value={`screen ${r.label}`} onSelect={() => go(r.href)}>
                {r.label}
              </CommandItem>
            ))}
          </CommandGroup>
          {incident ? (
            <CommandGroup heading="Incident (newest only)">
              <CommandItem value={`incident ${incident.id}`} onSelect={() => go("/")}>
                <span className="font-mono text-[12px]">{incident.id}</span>
              </CommandItem>
            </CommandGroup>
          ) : null}
          {runs.length ? (
            <CommandGroup heading="Runs in loaded events">
              {runs.map((r) => (
                <CommandItem key={r} value={`run ${r}`} onSelect={() => go(`/trace?run=${encodeURIComponent(r)}`)}>
                  <span className="font-mono text-[12px]">{r}</span>
                </CommandItem>
              ))}
            </CommandGroup>
          ) : null}
        </CommandList>
      </Command>
    </CommandDialog>
  );
}
