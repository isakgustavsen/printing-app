"use strict";

const boxes = Array.from(document.querySelectorAll("input[type=checkbox]"));
chrome.storage.local.get(boxes.map((b) => b.id)).then((saved) => {
  boxes.forEach((box) => {
    box.checked = Boolean(saved[box.id]);
    box.addEventListener("change", () => chrome.storage.local.set({ [box.id]: box.checked }));
  });
});
