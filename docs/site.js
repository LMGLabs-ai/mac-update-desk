"use strict";

const demo = document.querySelector("dialog");
const play = document.querySelector("#play-demo");
const video = demo.querySelector("video");
play.hidden = false;
play.addEventListener("click", () => {
  demo.showModal();
  video.play().catch(() => {
    // The native play control remains available when playback is blocked.
    video.focus();
  });
});
demo.addEventListener("close", () => video.pause());
demo.querySelector("a").addEventListener("click", () => demo.close());

const steps = document.querySelectorAll("#steps button");
const screens = document.querySelectorAll("#walk img");
steps.forEach(step => {
  step.addEventListener("click", () => {
    for (const button of steps) {
      button.setAttribute("aria-pressed", String(button === step));
      button.nextElementSibling.hidden = button !== step;
    }
    for (const screen of screens) {
      screen.hidden = !screen.src.endsWith("/" + step.dataset.screen + ".png");
    }
  });
});

const copy = document.querySelector("#copy-btn");
const command = document.querySelector("#command");
const message = document.querySelector("#message");
copy.hidden = false;
copy.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(command.textContent);
    message.textContent = "Copied. Paste into Terminal when ready.";
  } catch {
    const range = document.createRange();
    range.selectNodeContents(command);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    message.textContent = "Copy the selected command manually with ⌘C.";
  }
});
