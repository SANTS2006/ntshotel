/** Light or dark. Follows the device until the person chooses; the choice is kept in this browser. */
import { useSyncExternalStore } from "react";

const KEY = "hh.theme";
const listeners = new Set<() => void>();
const isDark = () => document.documentElement.classList.contains("dark");

function show(dark: boolean) {
  document.documentElement.classList.toggle("dark", dark);
  listeners.forEach((l) => l());
}

export function setTheme(dark: boolean) {
  try {
    localStorage.setItem(KEY, dark ? "dark" : "light");
  } catch {
    /* private browsing: the choice lasts until the page is closed */
  }
  show(dark);
}

const device = typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)") : null;
device?.addEventListener?.("change", (e) => {
  let chosen = null;
  try {
    chosen = localStorage.getItem(KEY);
  } catch {
    /* storage unavailable */
  }
  if (!chosen) show(e.matches);
});

export function useTheme(): [boolean, () => void] {
  const dark = useSyncExternalStore((l) => (listeners.add(l), () => listeners.delete(l)), isDark);
  return [dark, () => setTheme(!dark)];
}
