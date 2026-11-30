"use client";
import { useSyncExternalStore } from "react";

/**
 * Wall-clock ms, floored to the second, refreshed once per second. Used only for "N s ago" text, which never animates.
 * An external store keeps Date.now() out of render (required by cacheComponents prerendering): the server snapshot is 0.
 */
const subscribe = (cb: () => void) => {
  const t = setInterval(cb, 1000);
  return () => clearInterval(t);
};

export function useTick(): number {
  return useSyncExternalStore(
    subscribe,
    () => Math.floor(Date.now() / 1000) * 1000,
    () => 0,
  );
}
