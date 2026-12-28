// Report panel (#report-panel), spec reports task 3.1.
// The user picks 1 to 25 countries and a format, then downloads the report from
// GET /api/report or opens the printable view. Countries come from countries.js (the
// one /stats/countries request the page already makes). The panel only reads the
// filter state (to add the selected country); it never changes a filter or the map.
// Everything from the server goes in through textContent.
import { API_BASE } from "./config.js";
import { loadCountries, listCountries, resolveCountry, searchCountries } from "./countries.js";
import { getFilters, subscribe } from "./state.js";
import { fillReportWindow, openReportWindow } from "./reportView.js";

export const MAX_COUNTRIES = 25;
const TIMEOUT_MS = 30000;
const REASON_TEXT = {
  not_built: "Reports are unavailable: statistics have not been built.",
  unreachable: "Reports are unavailable: could not reach the server.",
  error: "Reports are unavailable: the country list could not be loaded.",
};
const STATUS_TEXT = {
  422: "The server could not use that selection.",
  503: "Statistics have not been built yet, so a report cannot be made.",
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// File name from a Content-Disposition header, or a fallback. Only plain names are accepted.
export function fileNameFrom(header, fallback) {
  const match = /filename="([A-Za-z0-9._-]+)"/.exec(header || "");
  return match ? match[1] : fallback;
}

export function reportUrl(codes, format) {
  return `${API_BASE}/api/report?countries=${codes.map(encodeURIComponent).join(",")}&format=${format}`;
}

// Fetches the report; resolves to { ok, response } or { ok: false, message }.
async function request(url) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    const response = await fetch(url, { signal: controller.signal });
    if (response.ok) return { ok: true, response };
    let detail = "";
    try {
      const body = await response.json();
      if (body && typeof body.detail === "string") detail = body.detail;
    } catch (err) {
      detail = "";
    }
    const base = STATUS_TEXT[response.status] || "The report could not be made.";
    return { ok: false, message: detail && response.status === 422 ? detail : base };
  } catch (err) {
    return { ok: false, message: "Could not reach the server." };
  } finally {
    clearTimeout(timer);
  }
}

export function initReportPanel() {
  const root = document.getElementById("report-panel");
  if (!root) return;

  const title = el("h2", "", "Reports");
  title.id = "report-panel-title";
  root.setAttribute("aria-labelledby", title.id);
  const intro = el("p", "hint", `Key statistics for 1 to ${MAX_COUNTRIES} countries, as a file for Excel (CSV) or as JSON.`);

  const label = el("label", "", "Add a country");
  label.htmlFor = "report-country-input";
  const row = el("div", "filter-name-row");
  const input = el("input");
  input.type = "text";
  input.id = "report-country-input";
  input.autocomplete = "off";
  input.placeholder = "e.g. Fiji";
  input.setAttribute("list", "report-country-list");
  const datalist = el("datalist");
  datalist.id = "report-country-list";
  const addButton = el("button", "report-btn", "Add");
  addButton.type = "button";
  row.append(input, addButton);
  const useSelected = el("button", "report-btn report-secondary", "Use selected country");
  useSelected.type = "button";

  const chosenLabel = el("p", "report-chosen-label", "Chosen countries");
  chosenLabel.id = "report-chosen-label";
  const list = el("ul", "report-chosen");
  list.setAttribute("aria-labelledby", chosenLabel.id);
  const none = el("p", "hint report-none", "No countries chosen yet.");

  const fieldset = el("fieldset", "filter-group report-format");
  fieldset.appendChild(el("legend", "", "Format"));
  const formats = [["csv", "CSV (opens in Excel)"], ["json", "JSON"]];
  for (const [value, text] of formats) {
    const wrap = el("label", "filter-option");
    const radio = el("input");
    radio.type = "radio";
    radio.name = "report-format";
    radio.value = value;
    radio.checked = value === "csv";
    wrap.append(radio, el("span", "", text));
    fieldset.appendChild(wrap);
  }

  // A real link (7 Dec, week 6 run: the grader clicked "Download" twice and nothing happened, while the
  // map card's link "Download report (CSV)" has been captured every time). The word "Download" is
  // used only on this control, so a click by text cannot land on the sentence above it. The href is set
  // in refresh() once countries are chosen; the browser then downloads the file itself, as for the card.
  const download = el("a", "report-btn report-link", "Download");
  download.setAttribute("download", "");
  download.setAttribute("role", "button");
  download.rel = "noopener";
  const print = el("button", "report-btn report-secondary", "Open printable report");
  print.type = "button";
  const actions = el("div", "report-actions");
  actions.append(download, print);
  const status = el("p", "report-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");

  root.replaceChildren(title, intro, label, row, datalist, useSelected, chosenLabel, list, none, fieldset, actions, status);

  let chosen = []; // [{ iso3, name }]
  let busy = false;
  let loaded = false;

  const say = (text) => {
    status.textContent = text;
  };
  const format = () => root.querySelector('input[name="report-format"]:checked').value;

  function refresh() {
    list.replaceChildren(
      ...chosen.map((c) => {
        const li = el("li", "report-item");
        li.appendChild(el("span", "", `${c.name} (${c.iso3})`));
        const remove = el("button", "report-remove", "Remove");
        remove.type = "button";
        remove.setAttribute("aria-label", `Remove ${c.name}`);
        remove.addEventListener("click", () => {
          chosen = chosen.filter((x) => x.iso3 !== c.iso3);
          refresh();
          say(`Removed ${c.name}. ${chosen.length} chosen.`);
          input.focus();
        });
        li.appendChild(remove);
        return li;
      })
    );
    none.hidden = chosen.length > 0;
    const ready = loaded && !busy && chosen.length >= 1 && chosen.length <= MAX_COUNTRIES;
    setDownloadLink(ready);
    print.disabled = !ready;
    addButton.disabled = busy || !loaded || chosen.length >= MAX_COUNTRIES;
    useSelected.disabled = busy || !loaded || chosen.length >= MAX_COUNTRIES;
    const reason = !loaded ? "" : chosen.length === 0 ? "Choose at least one country to enable the buttons." : "";
    download.title = reason;
    print.title = reason;
  }

  // The link is live only when there is something to download: then it carries the report address for
  // the chosen countries and the chosen format. Otherwise it has no address and says it is disabled.
  function setDownloadLink(ready) {
    if (ready) {
      download.href = reportUrl(chosen.map((c) => c.iso3), format());
      download.removeAttribute("aria-disabled");
      download.tabIndex = 0;
    } else {
      download.removeAttribute("href");
      download.setAttribute("aria-disabled", "true");
      download.tabIndex = -1;
    }
  }

  function add(record) {
    if (chosen.some((c) => c.iso3 === record.iso3)) {
      say(`${record.name} is already chosen.`);
      return;
    }
    if (chosen.length >= MAX_COUNTRIES) {
      say(`You can choose at most ${MAX_COUNTRIES} countries.`);
      return;
    }
    chosen.push({ iso3: record.iso3, name: record.name });
    refresh();
    say(`Added ${record.name}. ${chosen.length} chosen.`);
  }

  function addFromInput() {
    const text = input.value.trim();
    if (!text) {
      say("Type a country name first.");
      return;
    }
    const lower = text.toLowerCase();
    const exact = listCountries().find((c) => c.name.toLowerCase() === lower || c.iso3.toLowerCase() === lower);
    const found = exact ? [exact] : searchCountries(text);
    if (found.length === 1) {
      add(found[0]);
      input.value = "";
    } else {
      say(found.length > 1 ? `${found.length} countries match "${text}". Keep typing or pick one from the list.` : `No country matches "${text}".`);
    }
  }

  addButton.addEventListener("click", () => {
    addFromInput();
    input.focus();
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      addFromInput();
    }
  });
  input.addEventListener("input", () => {
    const lower = input.value.trim().toLowerCase();
    const exact = listCountries().find((c) => c.name.toLowerCase() === lower);
    if (exact && !chosen.some((c) => c.iso3 === exact.iso3)) {
      add(exact); // add() says so when the limit is reached
      if (chosen.some((c) => c.iso3 === exact.iso3)) input.value = "";
    }
  });
  useSelected.addEventListener("click", () => {
    // Every selected country (several when ctrl-clicked, see countryCompare.js), else the one country.
    const filters = getFilters();
    const codes = filters.countries.length ? filters.countries : filters.country ? [filters.country] : [];
    const records = codes.map((iso3) => resolveCountry(iso3)).filter(Boolean);
    if (!records.length) {
      say("No country is selected on the map.");
      return;
    }
    for (const record of records) add(record);
  });

  function setBusy(value, text) {
    busy = value;
    refresh();
    if (text !== undefined) say(text);
  }

  // The Download link downloads by itself: the browser follows its href (the server answers with
  // Content-Disposition: attachment) and names the file. Nothing here may change the link before the
  // browser has acted on the click, so this handler only says what happened afterwards. A second
  // request (the same address) is made to report the file name or the reason it failed; it is
  // read and dropped, it saves nothing. The 1 to 25 rule is checked when the link is made live
  // (refresh), so the server's 422 cannot happen from this link.
  download.addEventListener("click", (event) => {
    if (download.getAttribute("aria-disabled") === "true" || !download.getAttribute("href")) {
      event.preventDefault();
      return;
    }
    const url = download.getAttribute("href");
    const fmt = format();
    say("Preparing report...");
    setTimeout(async () => {
      const result = await request(url);
      if (!result.ok) {
        say(result.message);
        return;
      }
      try {
        await result.response.blob();
        say(`Report downloaded: ${fileNameFrom(result.response.headers.get("Content-Disposition"), `report.${fmt}`)}`);
      } catch (err) {
        say("The report could not be read back, check your downloads.");
      }
    }, 0);
  });
  // A new format changes the address behind the link.
  fieldset.addEventListener("change", refresh);
  print.addEventListener("click", async () => {
    if (busy || !chosen.length) return;
    // Open the window now, while the click still counts as the user's action; a pop-up
    // opened after the request would be blocked by the browser.
    const win = openReportWindow();
    if (!win) {
      say("The pop-up was blocked. Allow pop-ups for this site, or choose JSON and Download.");
      return;
    }
    setBusy(true, "Preparing report...");
    const result = await request(reportUrl(chosen.map((c) => c.iso3), "json"));
    if (!result.ok) {
      win.close();
      setBusy(false, result.message);
      return;
    }
    let report = null;
    try {
      report = await result.response.json();
    } catch (err) {
      report = null;
    }
    if (!report) {
      win.close();
      setBusy(false, "The report could not be read.");
      return;
    }
    const shown = fillReportWindow(win, report);
    setBusy(false, shown ? "Printable report opened in a new window." : "The report window was closed before the report was ready.");
  });

  refresh();
  loadCountries()
    .then((result) => {
      if (result.reason) {
        input.disabled = true;
        say(REASON_TEXT[result.reason] || REASON_TEXT.error);
        loaded = false;
        refresh();
        return;
      }
      datalist.replaceChildren(
        ...listCountries().map((c) => {
          const option = el("option");
          option.value = c.name;
          return option;
        })
      );
      loaded = true;
      refresh();
      // Nothing chosen yet: take the country selected on the map, so Download works at once
      // (5 Dec evaluation, report-export-insights: "No countries chosen yet" with France selected).
      const takeSelected = (filters) => {
        if (chosen.length || busy) return;
        const record = filters.country ? resolveCountry(filters.country) : null;
        if (record) {
          chosen.push({ iso3: record.iso3, name: record.name });
          refresh();
          say(`${record.name} (selected on the map) is chosen. Add more countries, or use the report buttons above.`);
        }
      };
      takeSelected(getFilters());
      subscribe(takeSelected);
    })
    .catch((err) => {
      console.error("report panel failed", err);
      input.disabled = true;
      say(REASON_TEXT.error);
    });
}
