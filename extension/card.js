// The TIFF 2027 card as print-ready SVG, one per side. The cards are pre-printed with the artwork, so only
// the text and the QR code are drawn. Same layout as the desktop app (src/cardprint/card/render.py).
"use strict";

const Card = (() => {
  const Qr = typeof CardQr !== "undefined" ? CardQr : require("./qr.js");

  // CR80 at 300 dpi. Boxes are [left, top, right, bottom] in the blank white areas of the artwork:
  // the front is portrait (648x1016), the back landscape (1016x648).
  const LONG = 1016;
  const SHORT = 648;
  const FRONT_BOX = [47, 689, 604, 971];
  const QR_BOX = [605, 165, 884, 444];
  const CODE_BOX = [605, 463, 884, 556];
  const FONT = "Arial, 'Liberation Sans', Helvetica, sans-serif";
  const NS = "http://www.w3.org/2000/svg";

  // Fiona badge type -> pre-printed card to load
  const DESIGNS = {
    aaa: "AAA", staff: "Staff", crew: "Staff", press: "Press", partner: "Partner", parter: "Partner",
    guest: "Guest", industry: "Industry", affiliated: "Affiliated",
  };

  function designFor(badgeType) {
    const key = (badgeType || "").trim().toLowerCase();
    return DESIGNS[key] || DESIGNS[key.replace(/ badge$/, "").trim()] || null;
  }

  // -- text fitting: `measure(text, size, bold)` returns a width in card pixels --

  const ascent = (size) => Math.ceil(size * 0.905); // Arial's metrics
  const descent = (size) => Math.ceil(size * 0.212);
  const lineHeight = (size) => ascent(size) + descent(size);

  function wrap(words, width, w) {
    const lines = [];
    let current = "";
    for (const word of words) {
      const trial = current ? `${current} ${word}` : word;
      if (current && w(trial) > width) {
        lines.push(current);
        current = word;
      } else current = trial;
    }
    if (current) lines.push(current);
    return lines;
  }

  function ellipsize(text, width, w) {
    if (w(text) <= width) return text;
    let chars = Array.from(text);
    while (chars.length && w(`${chars.join("")}…`) > width) chars = chars.slice(0, -1);
    return `${chars.join("").trimEnd()}…`;
  }

  /** The largest size at which the text fits in maxLines lines; cut off with "…" at the smallest size. */
  function fitText(text, bold, width, maxSize, minSize, maxLines, measure) {
    const words = text.split(/\s+/).filter(Boolean);
    for (let size = maxSize; size >= minSize; size -= 2) {
      const w = (s) => measure(s, size, bold);
      const lines = wrap(words, width, w);
      if (lines.length <= maxLines && lines.every((l) => w(l) <= width)) return { lines, size, bold };
    }
    const w = (s) => measure(s, minSize, bold);
    let lines = wrap(words, width, w);
    if (lines.length > maxLines) lines = [...lines.slice(0, maxLines - 1), lines.slice(maxLines - 1).join(" ")];
    return { lines: lines.map((l) => ellipsize(l, width, w)), size: minSize, bold };
  }

  /** Codes have no spaces: split evenly over as many lines as needed, never cut off. */
  function fitCode(code, width, height, measure) {
    const chars = Array.from(code);
    const split = (per) => {
      const lines = [];
      for (let i = 0; i < chars.length; i += per) lines.push(chars.slice(i, i + per).join(""));
      return lines;
    };
    for (let size = 52; size >= 8; size -= 2) {
      for (let n = 1; n <= chars.length && n * lineHeight(size) <= height; n++) {
        const lines = split(Math.ceil(chars.length / n));
        if (lines.every((l) => measure(l, size, true) <= width)) return { lines, size, bold: true };
      }
    }
    return { lines: split(Math.max(1, Math.floor(width / measure("W", 8, true)))), size: 8, bold: true };
  }

  /** Name on top (largest), then title (smallest), then company, centred in the white box. */
  function layoutFront({ name, title, company }, measure) {
    const [x0, y0, x1, y1] = FRONT_BOX;
    const width = x1 - x0 - 60, height = y1 - y0 - 48;
    const step = (size) => Math.floor(lineHeight(size) * 1.05);
    let blocks, total;
    for (const [nameLines, nameMax] of [[2, 64], [2, 52], [1, 64], [1, 48], [1, 40]]) {
      blocks = [];
      if (name) blocks.push({ ...fitText(name, true, width, nameMax, 34, nameLines, measure), gap: 0 });
      if (title) blocks.push({ ...fitText(title, false, width, 28, 22, 1, measure), gap: 10 });
      if (company) blocks.push({ ...fitText(company, false, width, 34, 26, 1, measure), gap: 4 });
      total = blocks.reduce((sum, b) => sum + b.lines.length * step(b.size) + b.gap, 0);
      if (total <= height) break;
    }
    const out = [];
    let y = y0 + 24 + Math.max(0, Math.floor((height - total) / 2));
    for (const { lines, size, bold, gap } of blocks) {
      y += gap;
      for (const text of lines) {
        out.push({ text, size, bold, x: (x0 + x1) / 2, y: y + ascent(size) });
        y += step(size);
      }
    }
    return out;
  }

  function layoutCode(code, measure) {
    const [x0, y0, x1, y1] = CODE_BOX;
    const { lines, size, bold } = fitCode(code, x1 - x0 - 20, y1 - y0 - 20, measure);
    const h = lineHeight(size);
    const top = (y0 + y1) / 2 - (h * lines.length) / 2;
    return lines.map((text, i) => ({ text, size, bold, x: (x0 + x1) / 2, y: top + i * h + ascent(size) }));
  }

  /** Whole-pixel modules, centred in the white box, which is the quiet zone. */
  function layoutQr(text) {
    const [x0, y0, x1, y1] = QR_BOX;
    const side = Math.min(x1 - x0, y1 - y0) - 28;
    const grid = Qr.encode(text);
    const scale = side >= grid.length ? Math.floor(side / grid.length) : side / grid.length;
    const width = scale * grid.length;
    return { grid, scale, x: x0 + Math.floor((x1 - x0 - width) / 2), y: y0 + Math.floor((y1 - y0 - width) / 2) };
  }

  // -- drawing --

  function el(doc, tag, attrs, parent) {
    const node = doc.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (parent) parent.appendChild(node);
    return node;
  }

  function drawTexts(doc, parent, texts) {
    for (const t of texts) {
      const node = el(doc, "text", {
        x: t.x, y: t.y, "font-size": t.size, "font-weight": t.bold ? 700 : 400, "text-anchor": "middle",
      }, parent);
      node.textContent = t.text;
    }
  }

  function side(doc, rotate180) {
    const svg = el(doc, "svg", { viewBox: `0 0 ${LONG} ${SHORT}`, "font-family": FONT, fill: "#000" });
    const group = el(doc, "g", rotate180 ? { transform: `rotate(180 ${LONG / 2} ${SHORT / 2})` } : {}, svg);
    return { svg, group };
  }

  /** Both sides, landscape as the printer takes them. The portrait front is turned 90° anticlockwise. */
  function render(doc, card, measure, { rotateFront = false, rotateBack = false } = {}) {
    const front = side(doc, rotateFront);
    drawTexts(doc, el(doc, "g", { transform: `translate(0 ${SHORT}) rotate(-90)` }, front.group),
      layoutFront(card, measure));

    const back = side(doc, rotateBack);
    if (card.qr) {
      const { grid, scale, x, y } = layoutQr(card.qr);
      let d = "";
      grid.forEach((row, r) => {
        for (let c = 0; c < row.length; c++) {
          if (!row[c]) continue;
          const start = c;
          while (row[c + 1]) c++;
          d += `M${start} ${r}h${c + 1 - start}v1h-${c + 1 - start}z`;
        }
      });
      el(doc, "path", { d, transform: `translate(${x} ${y}) scale(${scale})`, "shape-rendering": "crispEdges" },
        back.group);
    }
    if (card.code) drawTexts(doc, back.group, layoutCode(card.code, measure));
    return { front: front.svg, back: back.svg };
  }

  /** Measures text in the same font as it is printed in. */
  function measurer(doc) {
    const ctx = doc.createElement("canvas").getContext("2d");
    return (text, size, bold) => {
      ctx.font = `${bold ? 700 : 400} ${size}px ${FONT}`;
      return ctx.measureText(text).width;
    };
  }

  return { LONG, SHORT, FRONT_BOX, QR_BOX, CODE_BOX, DESIGNS, designFor, layoutFront, layoutCode, layoutQr, render, measurer };
})();

if (typeof module !== "undefined") module.exports = Card;
