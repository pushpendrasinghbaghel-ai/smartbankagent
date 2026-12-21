import puppeteer from "puppeteer-core";
const browser = await puppeteer.launch({ executablePath: process.env.BROWSER_PATH ?? "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe", headless: "new", defaultViewport: { width: 1440, height: 520 } });
const page = await browser.newPage();
await page.setRequestInterception(true);
page.on("request", (r) => r.url().endsWith("/oauth2/userinfo")
  ? r.respond({ status: 200, contentType: "application/json", body: JSON.stringify({ user: "pushpendrasinghbaghel-ai", email: "pushpendra.singhbaghel@dynatrace.com" }) })
  : r.continue());
await page.goto("http://localhost:5173/", { waitUntil: "networkidle0" });
await page.screenshot({ path: `${process.env.SHOT_DIR}/5-badge.png`, clip: { x: 0, y: 0, width: 1440, height: 520 } });
await page.screenshot({ path: `${process.env.SHOT_DIR}/6-welcome-b.png` });
await browser.close();
