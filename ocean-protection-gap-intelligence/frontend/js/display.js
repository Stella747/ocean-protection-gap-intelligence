// Display settings (6 Dec): light or dark theme, text size and colour scheme.
// Each choice is a data attribute on <html> (data-theme, data-text, data-scheme) that the
// "Display settings" block at the end of styles.css reacts to, and is kept in localStorage so
// it survives a reload and later visits. Unknown or missing values fall back to the default.
// All text goes in with textContent.
const SETTINGS = [
  {
    key: "theme",
    storage: "displayTheme",
    label: "Theme",
    options: [["light", "Light"], ["dark", "Dark"]],
  },
  {
    key: "text",
    storage: "displayText",
    label: "Text size",
    options: [["normal", "Normal"], ["large", "Large"], ["xlarge", "Extra large"]],
  },
  {
    key: "scheme",
    storage: "displayScheme",
    label: "Colour scheme",
    options: [["green", "Green (default)"], ["blue", "Blue"], ["purple", "Purple"], ["contrast", "High contrast"]],
  },
];

function store() {
  try {
    return window.localStorage;
  } catch (err) {
    return null; // blocked storage: the settings still work until the page closes
  }
}

function allowed(setting, value) {
  return setting.options.some(([id]) => id === value);
}

export function getDisplay() {
  const s = store();
  const out = {};
  for (const setting of SETTINGS) {
    let value = null;
    try {
      value = s ? s.getItem(setting.storage) : null;
    } catch (err) {
      value = null;
    }
    out[setting.key] = allowed(setting, value) ? value : setting.options[0][0];
  }
  return out;
}

// Puts the values on <html>; the first option of each setting is the default.
export function applyDisplay(values) {
  const root = document.documentElement;
  for (const setting of SETTINGS) {
    const value = allowed(setting, values[setting.key]) ? values[setting.key] : setting.options[0][0];
    root.setAttribute(`data-${setting.key}`, value);
  }
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function initDisplay() {
  const current = getDisplay();
  applyDisplay(current);

  const root = document.getElementById("display-panel");
  if (!root) return;
  const title = el("h2", "", "Display settings");
  title.id = "display-panel-title";
  root.setAttribute("aria-labelledby", title.id);
  const grid = el("div", "display-grid");
  for (const setting of SETTINGS) {
    const id = `display-${setting.key}`;
    const label = el("label", "", setting.label);
    label.htmlFor = id;
    const select = el("select");
    select.id = id;
    for (const [value, text] of setting.options) {
      const option = el("option", "", text);
      option.value = value;
      select.append(option);
    }
    select.value = current[setting.key];
    select.addEventListener("change", () => {
      current[setting.key] = select.value;
      applyDisplay(current);
      const s = store();
      try {
        if (s) s.setItem(setting.storage, select.value);
      } catch (err) {
        // full or blocked: the choice still applies for this visit
      }
    });
    const field = el("div", "display-field");
    field.append(label, select);
    grid.append(field);
  }
  root.replaceChildren(title, grid);
}
