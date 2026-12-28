// Country search: a text input with a native datalist of country names and a
// Clear button. Writes only through setFilters({ country }); follows the state
// so a map click or a command shows the country name here too.
import { loadCountries, listCountries, resolveCountry, searchCountries } from "./countries.js";
import { getFilters, setFilters, subscribe } from "./state.js";

const REASON_TEXT = {
  not_built: "Country search is unavailable: statistics have not been built.",
  unreachable: "Country search is unavailable: could not reach the server.",
  error: "Country search is unavailable: the country list could not be loaded.",
};

// Exact (case-insensitive, trimmed) name match, or null.
function exactMatch(text) {
  const q = String(text || "").trim().toLowerCase();
  if (!q) return null;
  return listCountries().find((c) => c.name.toLowerCase() === q) || null;
}

export function initCountrySearch() {
  const mount = document.getElementById("country-search");
  if (!mount) return;

  const heading = document.createElement("h2");
  heading.textContent = "Country";

  const block = document.createElement("div");
  block.className = "filter-name";
  const label = document.createElement("label");
  label.htmlFor = "country-search-input";
  label.textContent = "Find a country";
  const row = document.createElement("div");
  row.className = "filter-name-row";
  const input = document.createElement("input");
  input.type = "text";
  input.id = "country-search-input";
  input.name = "country-search-input";
  input.setAttribute("list", "country-search-list");
  input.autocomplete = "off";
  input.placeholder = "e.g. France";
  const datalist = document.createElement("datalist");
  datalist.id = "country-search-list";
  const clear = document.createElement("button");
  clear.type = "button";
  clear.className = "filter-name-clear";
  clear.textContent = "Clear";
  clear.setAttribute("aria-label", "Clear country selection");
  row.append(input, clear);
  const message = document.createElement("p");
  message.className = "hint";
  message.id = "country-search-message";
  message.setAttribute("aria-live", "polite");
  input.setAttribute("aria-describedby", message.id);
  block.append(label, row, datalist, message);
  mount.replaceChildren(heading, block);

  let lastCountry = getFilters().country;

  const updateClear = () => {
    clear.disabled = input.value === "" && getFilters().country === null;
  };
  const say = (text) => {
    message.textContent = text;
  };

  // Shows the state's country in the field. Leaves the text alone when it
  // already resolves to that country, so typing is not overwritten.
  const sync = (country) => {
    if (country) {
      const record = resolveCountry(country);
      const name = record ? record.name : String(country);
      const current = exactMatch(input.value);
      if (!current || current.iso3.toUpperCase() !== String(country).toUpperCase()) {
        input.value = name;
      }
      say("");
    } else if (lastCountry) {
      input.value = "";
      say("");
    }
    lastCountry = country;
    updateClear();
  };

  const select = (record) => {
    say("");
    setFilters({ country: record.iso3 });
  };

  const clearNow = () => {
    input.value = "";
    say("");
    setFilters({ country: null });
    updateClear();
  };

  input.addEventListener("input", () => {
    const match = exactMatch(input.value);
    if (match) {
      select(match);
    } else {
      say("");
    }
    updateClear();
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      const text = input.value.trim();
      if (!text) return;
      const exact = exactMatch(text);
      if (exact) return select(exact);
      const found = searchCountries(text);
      if (found.length === 1) {
        input.value = found[0].name;
        return select(found[0]);
      }
      say(found.length > 1 ? `${found.length} countries match, keep typing or pick one from the list.` : "No country matches.");
    } else if (event.key === "Escape" && input.value !== "") {
      event.preventDefault();
      clearNow();
    }
  });
  clear.addEventListener("click", () => {
    clearNow();
    input.focus();
  });

  subscribe((filters) => sync(filters.country));
  updateClear();

  loadCountries()
    .then((result) => {
      if (result.reason) {
        input.disabled = true;
        say(REASON_TEXT[result.reason] || REASON_TEXT.error);
        updateClear();
        return;
      }
      datalist.replaceChildren(
        ...listCountries().map((c) => {
          const option = document.createElement("option");
          option.value = c.name;
          return option;
        })
      );
      const current = getFilters().country;
      lastCountry = null; // force the field to show a country chosen before load
      sync(current);
    })
    .catch((err) => {
      console.error("country search failed", err);
      input.disabled = true;
      say(REASON_TEXT.error);
    });
}
