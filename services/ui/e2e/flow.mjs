import puppeteer from "puppeteer-core";
const browser = await puppeteer.launch({ executablePath: process.env.BROWSER_PATH ?? "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe", headless: "new" });
const page = await browser.newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(`[pageerror] ${e.message}`));
page.on("console", (m) => { if (m.type() === "error") errors.push(`[console.error] ${m.text().slice(0, 200)}`); });
const text = () => page.evaluate(() => document.body.innerText);
const waitFor = async (pred, label, ms = 30000) => {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) { if (await page.evaluate(pred)) return true; await new Promise((r) => setTimeout(r, 300)); }
  console.log("TIMEOUT waiting for", label); return false;
};
await page.goto("http://localhost:5173/", { waitUntil: "networkidle0" });
await page.evaluate(() => [...document.querySelectorAll("button.chip")].find((b) => b.textContent.includes("Transfer")).click());
const card = await waitFor(() => !!document.querySelector(".card"), "confirm card");
console.log("confirm card shown:", card, "| root alive:", await page.evaluate(() => document.getElementById("root").children.length));
if (card) console.log("card text:", (await page.evaluate(() => document.querySelector(".card").innerText)).replace(/\n/g, " | "));
if (card) {
  await page.evaluate(() => document.querySelector(".card button.primary").click());
  const done = await waitFor(() => document.body.innerText.includes("Done. INR"), "done reply");
  console.log("transfer completed in UI:", done, "| card gone:", await page.evaluate(() => !document.querySelector(".card")));
}
await page.evaluate(() => document.querySelector(".thumbs button")?.click());
await new Promise((r) => setTimeout(r, 1500));
console.log("thumb marked:", await page.evaluate(() => !!document.querySelector(".thumbs button.on")));
console.log("--- page text ---\n" + (await text()).slice(0, 700));
console.log("--- errors ---\n" + (errors.join("\n") || "none"));
await browser.close();
