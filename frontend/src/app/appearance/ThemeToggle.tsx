import { useSyncExternalStore } from "react";
import { CREATIVE_THEME_KEY, createCreativeThemeStore } from "./themeSelection";

const media = typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)") : null;
const themeStore = createCreativeThemeStore({
  read: () => window.localStorage.getItem(CREATIVE_THEME_KEY),
  save: (theme) => window.localStorage.setItem(CREATIVE_THEME_KEY, theme),
  system: () => media?.matches ? "dark" : "light",
  paint: (theme) => { document.documentElement.dataset.creativeTheme = theme; },
});

media?.addEventListener?.("change", themeStore.systemChanged);
window.addEventListener("storage", (event) => {
  if (event.key !== CREATIVE_THEME_KEY && event.key !== null) return;
  // Ignore a sessionStorage event and tolerate a browser that denies local storage.
  try {
    if (event.storageArea !== window.localStorage) return;
  } catch { return; }
  themeStore.storageChanged();
});

export function ThemeToggle() {
  const theme = useSyncExternalStore(themeStore.subscribe, themeStore.getSnapshot);
  const nextIsDark = theme === "light";
  const label = nextIsDark ? "切换为深色主题" : "切换为浅色主题";
  return <button className="creativeThemeToggle" type="button" aria-label={label} title={label} onClick={themeStore.toggle}>
    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round">
      {nextIsDark
        ? <path d="M20.9 13.2A8.9 8.9 0 0 1 10.8 3.1a9 9 0 1 0 10.1 10.1Z" />
        : <><circle cx="12" cy="12" r="4.1" /><path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4m0-14.2-1.4 1.4M6.3 17.7l-1.4 1.4" /></>}
    </svg>
    <span>{nextIsDark ? "深色" : "浅色"}</span>
  </button>;
}
