// Opens the live app in a real browser, so it counts as a visit, and wakes it if it is asleep.
// A plain HTTP request is not enough: the app only starts a session from a browser.
// Exits with an error if the app does not load, so a failed run is visible in the Actions tab.
import { chromium } from "playwright-core";

const URL = process.env.APP_URL || "https://ihuzaai.streamlit.app";
const READY = "Procurement matching"; // sidebar text, shown only once the app has rendered
const LIMIT_MS = 8 * 60 * 1000;       // a cold start installs packages and can take minutes

const browser = await chromium.launch({ channel: "chrome" });
let ok = false;
try {
  const page = await browser.newPage();
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 90_000 });
  const start = Date.now();
  while (!ok && Date.now() - start < LIMIT_MS) {
    const wake = page.getByRole("button", { name: /get this app back up/i });
    if (await wake.isVisible().catch(() => false)) {
      console.log("App was asleep: waking it");
      await wake.click().catch(() => {});
    }
    for (const frame of page.frames()) {
      if (await frame.getByText(READY).first().isVisible().catch(() => false)) ok = true;
    }
    if (!ok) await page.waitForTimeout(3000);
  }
  if (ok) {
    await page.waitForTimeout(10_000); // stay connected briefly, like a real visit
    console.log(`App is awake (ready after ${Math.round((Date.now() - start) / 1000)} s)`);
  } else {
    console.error("App did not load in time");
  }
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT });
} finally {
  await browser.close();
}
process.exit(ok ? 0 : 1);
