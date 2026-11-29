import test from "node:test";
import assert from "node:assert/strict";
import { createCreativeThemeStore, CREATIVE_THEME_KEY } from "../src/app/appearance/themeSelection.ts";

function setup({ preference = null, system = "light", blocked = false } = {}) {
  const paint = [];
  const saved = [];
  const effects = {
    read() { if (blocked) throw new Error(); return preference; },
    save(value) { if (blocked) throw new Error(); preference = value; saved.push(value); },
    system: () => system,
    paint: (value) => paint.push(value),
  };
  return { store: createCreativeThemeStore(effects), paint, saved, effects,
    system: (value) => { system = value; }, preference: (value) => { preference = value; } };
}

test("first visit follows system and unresolved storage is not considered a manual setting", () => {
  const t = setup({ preference: "bad value", system: "dark" });
  const events = [];
  const unsubscribe = t.store.subscribe(() => events.push(t.store.getSnapshot()));
  assert.equal(t.store.getSnapshot(), "dark");
  t.system("light"); t.store.systemChanged(); t.store.systemChanged();
  assert.deepEqual(events, ["light"]);
  assert.deepEqual(t.paint, ["dark", "light"]);
  assert.deepEqual(t.saved, []);
  unsubscribe();
  t.store.toggle();
  assert.deepEqual(events, ["light"]);
});

test("manual choice overrides system and initializes a refreshed instance", () => {
  assert.equal(CREATIVE_THEME_KEY, "loreguard.creative-theme.v1");
  const t = setup({ system: "dark" });
  t.store.toggle();
  assert.deepEqual(t.saved, ["light"]);
  t.system("light"); t.store.systemChanged();
  t.system("dark"); t.store.systemChanged();
  assert.equal(t.store.getSnapshot(), "light");
  assert.equal(createCreativeThemeStore(t.effects).getSnapshot(), "light");
});

test("storage change updates preference, removing it restores system tracking", () => {
  const t = setup({ preference: "dark" });
  t.preference("light"); t.store.storageChanged();
  assert.equal(t.store.getSnapshot(), "light");
  t.system("dark"); t.store.systemChanged();
  assert.equal(t.store.getSnapshot(), "light");
  t.preference(null); t.store.storageChanged();
  assert.equal(t.store.getSnapshot(), "dark");
});

test("denied storage can still switch for the current page without reload or persistence", () => {
  const t = setup({ blocked: true });
  assert.equal(t.store.getSnapshot(), "light");
  t.store.toggle();
  assert.equal(t.store.getSnapshot(), "dark");
  assert.deepEqual(t.paint, ["light", "dark"]);
  assert.deepEqual(t.saved, []);
  assert.equal(createCreativeThemeStore(t.effects).getSnapshot(), "light");
});
