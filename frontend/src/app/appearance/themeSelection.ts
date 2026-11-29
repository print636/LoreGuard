export type CreativeTheme = "light" | "dark";

export const CREATIVE_THEME_KEY = "loreguard.creative-theme.v1";

type ThemeEffects = {
  read: () => string | null;
  save: (theme: CreativeTheme) => void;
  system: () => CreativeTheme;
  paint: (theme: CreativeTheme) => void;
};

export function createCreativeThemeStore(effects: ThemeEffects) {
  const listeners = new Set<() => void>();
  function readPreference(): CreativeTheme | null {
    try {
      const value = effects.read();
      return value === "dark" || value === "light" ? value : null;
    } catch {
      // Private/restricted browsers can deny localStorage. Theme still works in memory.
      return null;
    }
  }

  let manual = readPreference();
  let theme = manual ?? effects.system();
  effects.paint(theme);

  function refresh() {
    const next = manual ?? effects.system();
    if (next === theme) return;
    theme = next;
    effects.paint(theme);
    for (const listener of listeners) listener();
  }

  return {
    getSnapshot: () => theme,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    toggle() {
      manual = theme === "dark" ? "light" : "dark";
      try { effects.save(manual); } catch { /* A manual selection still lasts for this page session. */ }
      refresh();
    },
    systemChanged: refresh,
    storageChanged() {
      manual = readPreference();
      refresh();
    },
  };
}
