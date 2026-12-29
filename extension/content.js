// Adds a "Print card" button to accreditations in Fiona Online. Fiona opens every panel in a frame of its own
// (?blade=accreditations/detail&id=...), so this runs once per panel and the address says whose card it is.
"use strict";

(() => {
  const params = new URLSearchParams(window.location.search);
  const id = params.get("id");
  if (params.get("blade") !== "accreditations/detail" || !/^[0-9a-f-]{36}$/i.test(id || "")) return;

  const DEFAULTS = { singleSided: false, rotateFront: false, rotateBack: false };
  const READY = ["approved", "invoiced", "paid", "exported"];
  const DONE = ["printed", "delivered"];
  const VOID = ["declined", "deleted"];

  // The "Badge printed" box in the status list of the accreditation's Badges section.
  const STATUS_LIST = "/api/ext/statuslists/b6dd1cd0-d59a-4870-b997-0d35acc3ae27";
  const BADGE_PRINTED = "4117e996-c714-45cc-ae2a-6db8e72aab83";

  // -- data --------------------------------------------------------------------------------------------

  async function request(url, method = "GET") {
    let response;
    try {
      response = await fetch(url, {
        method,
        cache: "no-store",
        headers: { Accept: "application/json", "X-Requested-With": "XMLHttpRequest" },
      });
    } catch {
      throw new Error("Could not reach Fiona. Check the connection.");
    }
    const html = (response.headers.get("content-type") || "").includes("html"); // the login page
    if (response.status === 401 || response.status === 403 || (response.ok && html)) {
      throw new Error("Fiona did not give access. Log in again.");
    }
    if (!response.ok) throw new Error(`Fiona answered with an error (${response.status}).`);
    return response;
  }

  const api = async (path) => (await request(`/api/ext/accreditation/${id}/${path}`)).json();

  /** The "Badge printed" box; checkedBy and checkedOn are set when it is checked. */
  async function readBox() {
    const { rows } = await (await request(`${STATUS_LIST}/values/${id}?editionTypeId=null`)).json();
    const box = (rows || []).find((row) => String(row.id).toLowerCase() === BADGE_PRINTED);
    if (!box) throw new Error("This accreditation has no such box.");
    return box;
  }

  /** Checks the box, unless it already is (that keeps the first date and name), and makes sure it was saved. */
  async function checkBox() {
    if ((await readBox()).checkedBy) return;
    await request(`${STATUS_LIST}/value/${BADGE_PRINTED}/check/${id}`, "POST");
    if (!(await readBox()).checkedBy) throw new Error("Fiona did not save it.");
  }

  const statusOf = (badge) => ((badge.status && badge.status.key) || "").toLowerCase();

  /** The badge that goes on the card: a ready one first, then one already printed, then any other. */
  function pickBadge(badges) {
    const rank = (b) => {
      const s = statusOf(b);
      return s === "approved" ? 0 : READY.includes(s) ? 1 : DONE.includes(s) ? 2 : 3;
    };
    return badges.filter((b) => !VOID.includes(statusOf(b))).sort((a, b) => rank(a) - rank(b))[0] || null;
  }

  const badgeType = (badge) => (badge && badge.guestbookBadge && badge.guestbookBadge.description) || "";

  async function loadCard() {
    const [section, badges, box] = await Promise.all([
      api("sections/badges"),
      api("badges"),
      readBox().catch(() => null), // no reason to stop printing; checking the box afterwards reports it
    ]);
    // Fiona saves edits half a second after they are made, so what is on the page wins over what is stored.
    const field = (name) => {
      const input = document.querySelector(`.section-badges input[name="${name}"]`);
      const value = input ? input.value : section.data[name];
      return String(value || "").split(/\s+/).filter(Boolean).join(" ");
    };
    const badge = pickBadge(badges);
    const revoked = ((section.customFields || {})["accreditation-badges-revoked"] || {}).value;
    return {
      name: field("nameOnBadge"),
      title: field("professionOnBadge"),
      company: field("companyOnBadge"),
      qr: field("qrCodeOnBadge"),
      code: String((badge && badge.code) || "").trim(),
      badge,
      printed: box && box.checkedBy ? box : null,
      revoked: Boolean(revoked) && !/^(false|no|nei|0)$/i.test(String(revoked)),
    };
  }

  function printedBefore({ checkedBy, checkedOn }) {
    const by = typeof checkedBy === "string" ? checkedBy : checkedBy.description;
    const on = new Date(checkedOn || NaN);
    const details = [by && `by ${by}`, !Number.isNaN(on.getTime()) && `on ${on.toLocaleDateString("en-GB")}`].filter(Boolean);
    return `This card has been printed before${details.length ? ` (${details.join(" ")})` : ""}.`;
  }

  function problems(card) {
    const out = [];
    const type = badgeType(card.badge);
    if (card.printed) out.push(printedBefore(card.printed));
    if (card.revoked) out.push("The badge is marked as revoked.");
    if (!card.badge) out.push("There is no badge on this accreditation.");
    else {
      const status = statusOf(card.badge);
      if (DONE.includes(status)) out.push(`The badge is already marked as "${card.badge.status.description}".`);
      else if (!READY.includes(status)) {
        out.push(`The badge is not approved (status: ${(card.badge.status || {}).description || "none"}).`);
      }
      if (!Card.designFor(type)) out.push(`There is no pre-printed card for the badge type "${type}".`);
    }
    if (!card.qr) out.push("The QR code is missing.");
    if (!card.code) out.push("The badge code is missing.");
    return out;
  }

  // -- printing ----------------------------------------------------------------------------------------

  /** Opens the print dialog with one page per side. print() returns when the dialog is closed. */
  function printPages(build) {
    document.getElementById("cardprint-frame")?.remove();
    const frame = document.createElement("iframe");
    frame.id = "cardprint-frame";
    frame.setAttribute("aria-hidden", "true");
    frame.tabIndex = -1;
    frame.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0";
    document.body.appendChild(frame);
    const doc = frame.contentDocument;
    doc.title = "Access card"; // the print job's name: no personal data in the print queue
    const style = doc.createElement("style");
    // A card at 300 dpi is 86.02 x 54.86 mm. The height is a hair less, so rounding never adds a blank page.
    style.textContent = `
      @page { size: 86.02mm 54.86mm; margin: 0 }
      html, body { margin: 0; padding: 0; background: #fff }
      svg { display: block; width: 86.02mm; height: 54.8mm; overflow: hidden; break-inside: avoid }
      svg + svg { break-before: page }`;
    doc.head.appendChild(style);
    build(doc).forEach((svg) => doc.body.appendChild(svg));
    frame.contentWindow.focus();
    frame.contentWindow.print();
  }

  /** Returns false if the operator stopped before the back was printed. */
  async function printCard(card) {
    const settings = await chrome.storage.local.get(DEFAULTS);
    const sides = (doc) => Card.render(doc, card, Card.measurer(doc), settings);
    if (!settings.singleSided) {
      printPages((doc) => { const s = sides(doc); return [s.front, s.back]; });
      return true;
    }
    printPages((doc) => [sides(doc).front]);
    if (!window.confirm("Front sent to the printer.\n\nTurn the card over, feed it back in and press OK to print the back.")) {
      return false;
    }
    printPages((doc) => [sides(doc).back]);
    return true;
  }

  /** Chrome does not say whether anything was printed or the dialog was cancelled, so ask. */
  async function finish(card, onSave) {
    if (card.printed) return ""; // a reprint: the box is already checked
    if (!window.confirm("Did the card print correctly?\n\nOK checks \"Badge printed\" in Fiona.")) return "";
    onSave();
    try {
      await checkBox();
    } catch (error) {
      throw new Error(`"Badge printed" was not checked. Check it by hand in Fiona. (${error.message})`);
    }
    return "\"Badge printed\" is checked in Fiona.";
  }

  // -- button ------------------------------------------------------------------------------------------

  function icon(className, strokeWidth, path) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    const attributes = { class: className, viewBox: "0 0 16 16", fill: "none", stroke: "currentColor",
      "stroke-width": strokeWidth, "stroke-linejoin": "round", "aria-hidden": "true" };
    for (const [name, value] of Object.entries(attributes)) svg.setAttribute(name, value);
    svg.appendChild(document.createElementNS(ns, "path")).setAttribute("d", path);
    return svg;
  }

  function span(className) {
    const node = document.createElement("span");
    node.className = className;
    return node;
  }

  function addButton(header) {
    const box = document.createElement("div");
    box.id = "cardprint";
    const button = document.createElement("button");
    button.type = "button";
    button.id = "cardprint-button";
    button.className = "btn"; // the rest of the look is in content.css
    const label = span("cp-label");
    const code = span("cp-code");
    button.append(icon("cp-icon", 1.5, "M4 6V2h8v4M4 12H2V6h12v6h-2M4 9.5h8V14H4z"),
      icon("cp-spinner", 2, "M8 2a6 6 0 1 1-6 6"), label);
    const message = document.createElement("span");
    message.id = "cardprint-message";
    message.setAttribute("role", "status");
    box.append(button, message);
    header.appendChild(box);

    const say = (text, isError = false) => {
      message.textContent = text;
      message.classList.toggle("is-error", isError);
    };
    const ready = (text = "Print card") => {
      label.textContent = text;
      button.removeAttribute("aria-busy");
      button.removeAttribute("aria-disabled");
    };
    const busy = (text) => {
      label.textContent = text;
      button.setAttribute("aria-busy", "true");
      button.setAttribute("aria-disabled", "true");
    };
    // The pre-printed card to load; left out if there is none for the badge.
    const showCode = (badge) => {
      code.textContent = Card.designFor(badgeType(badge)) || "";
      if (code.textContent) button.append(" ", code); // the space is for screen readers
      else code.remove();
    };

    ready();
    api("badges").then((badges) => showCode(pickBadge(badges))).catch(() => {}); // a click reports errors

    button.addEventListener("click", async () => {
      if (button.getAttribute("aria-disabled") === "true") return; // also stops a double-click printing twice
      say("");
      busy("Preparing…");
      let card;
      try {
        card = await loadCard();
      } catch (error) {
        ready("Try again");
        say(error.message, true);
        return;
      }
      try {
        showCode(card.badge);
        if (!card.name) throw new Error("There is no name to print. Fill in the name on the badge.");
        const found = problems(card);
        if (found.length && !window.confirm(`${found.join("\n")}\n\nPrint the card anyway?`)) return;
        if (await printCard(card)) say(await finish(card, () => busy("Saving…")));
      } catch (error) {
        say(error.message, true); // not "Try again": the card may already be printed
      } finally {
        ready();
      }
    });
  }

  function tryAdd() {
    if (document.getElementById("cardprint-button")) return true;
    const header = document.querySelector(".blade-accreditations-detail article > header .showcase-header");
    if (header) addButton(header);
    return Boolean(header);
  }

  if (!tryAdd()) {
    const observer = new MutationObserver(() => { if (tryAdd()) observer.disconnect(); });
    observer.observe(document.documentElement, { childList: true, subtree: true });
  }
})();
