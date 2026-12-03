// Run with `npm test`. KYO-999: the preview of a prompt sent to an idle session is drawn from
// the composer at the press with the builders that draw the turn when it lands, so the links
// of its text, the chips of its record and path marks and the images of its files are the
// turn's, and the turn replaces it without the chat moving. A file attached in the composer
// is drawn from the bytes the composer holds, with no request for it. A machine with no
// Chrome skips these.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { openPage, type Page } from "./chrome.ts";

let page: Page | null = null;
before(async () => { page = await openPage(); });
after(async () => { await page?.close(); });

const AT = "2026-11-12T10:00:00.000Z";
const later = (seconds: number) => new Date(Date.parse(AT) + seconds * 1000).toISOString();
const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));
const PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";
const SHA = "a".repeat(64);

const resolved = {
  found: true, given: "docs/plan.md", line: null, media_type: "text/markdown",
  mtime_ns: 1, name: "plan.md", ok: true, path: "docs/plan.md", root: "store",
  size: 10, text: true, type: "file",
};

async function open(here: Page): Promise<void> {
  await here.reload();
  await here.run(`(() => {
    window.kyo.project({ project: "p", scope: "server/p" });
    window.kyo.menu({ project: "p", current: "S1", changes: null, sessions: { sessions: [
      { session_id: "S1", title: "t", live: true, first_seen: "${AT}", remote_control_url: null },
    ] } });
    window.kyo.screen({ screen: { state: "idle" } });
    window.kyo.apply(${JSON.stringify({
      turns: [{ id: "t1", at: AT, text: "The first prompt" }],
      replies: Array.from({ length: 10 }, (_, index) => ({
        message_id: `m${index}`, at: later(index + 1), text: "A paragraph of reply that takes room. ".repeat(20),
      })),
    })});
    window.kyo.filesResolved({ given: "docs/plan.md", session: "S1", status: 200, document: ${JSON.stringify(resolved)} });
  })()`);
}

/** What a drawn prompt holds that the person can press: its links, its chips and its images. */
const read = (selector: string) => `(() => {
  const turn = document.querySelector(${JSON.stringify(selector)});
  return {
    links: [...turn.querySelectorAll("a")].map((a) => [a.textContent, a.className, a.title, a.dataset.given ?? ""]),
    chips: [...turn.querySelectorAll(".turn-place")].map((c) => [c.dataset.place, c.textContent]),
    images: [...turn.querySelectorAll("img.turn-image")].map((i) => i.getAttribute("src")),
    height: Math.round(turn.getBoundingClientRect().height),
  };
})()`;

interface Drawn { links: string[][]; chips: string[][]; images: (string | null)[]; height: number }

const TEXT = "Check docs/plan.md against the record";
const marks = [{ line: 0, items: [
  { kind: "record", id: "KYO-717", words: "KYO-717 Records view" },
  { kind: "path", root: "store", path: "docs/plan.md", lines: [1, 1], words: "Plan" },
] }];
// The lines `kyo serve` writes above the paragraph, which is what the turn is drawn from.
const landed = `on record KYO-717 "Records view"\non file docs/plan.md in the store repository line 1 "Plan"\n${TEXT}`;

test("the preview's links and chips are the turn's for a prompt naming a record and a path", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  await open(page);
  await page.run(`window.kyo.draft(${JSON.stringify({ boxes: [{ id: "a", text: TEXT, marks }], etag: "e1" })})`);
  await page.run(`document.querySelector("#boxes .box .box-send").click()`);
  const preview = await page.run<Drawn>(read("#chat .turn.sending"));
  assert.ok(preview.links.some((link) => link[0] === "docs/plan.md"), "the path in the words is a link");
  assert.equal(preview.chips.length, 2, "the record and the path are chips");
  await page.run(`window.kyo.sent({ id: "m1" })`);
  await page.run(`window.kyo.held({ outcome: "delivered", id: "m1", held: null })`);
  await page.run(`window.kyo.apply(${JSON.stringify({ turns: [{ id: "t2", at: later(90), text: landed }] })})`);
  await wait(50);
  assert.equal(await page.run<number>(`document.querySelectorAll("#chat .turn.sending").length`), 0);
  const turn = await page.run<Drawn>(read('#chat .turn[data-key="t:t2"]'));
  assert.deepEqual(preview.links, turn.links);
  assert.deepEqual(preview.chips, turn.chips);
  assert.equal(preview.height, turn.height);
});

test("an image attached in the composer is drawn in the preview from its own bytes, with no request", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  await open(page);
  await page.run(`window.kyo.draft(${JSON.stringify({ boxes: [{ id: "a", text: "Look at this", marks: [] }], etag: "e1" })})`);
  await page.run(`window.kyo.composer.select(0, 4)`);
  await page.run(`(() => {
    const data = new DataTransfer();
    data.items.add(new File([Uint8Array.from(atob(${JSON.stringify(PNG)}), (c) => c.charCodeAt(0))], "shot.png", { type: "image/png" }));
    document.activeElement.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
  })()`);
  await wait(200);
  const ref = await page.run<string>(`window.posted.filter((m) => m.name === "attach").at(-1).body.ref`);
  await page.run(`window.kyo.attached({ ref: ${JSON.stringify(ref)}, id: ${JSON.stringify(SHA)}, path: "/srv/files/${SHA}.png" })`);
  await page.run(`window.posted.length = 0`);
  await page.run(`document.querySelector("#boxes .box .box-send").click()`);
  const preview = await page.run<Drawn>(read("#chat .turn.sending"));
  assert.deepEqual(preview.images, [`data:image/png;base64,${PNG}`]);
  await page.run(`window.kyo.sent({ id: "m1" })`);
  await page.run(`window.kyo.held({ outcome: "delivered", id: "m1", held: null })`);
  await page.run(`window.kyo.apply(${JSON.stringify({ turns: [{
    id: "t2", at: later(90), text: `attached /srv/files/${SHA}.png\nLook at this`,
  }] })})`);
  const turn = await page.run<Drawn>(read('#chat .turn[data-key="t:t2"]'));
  assert.deepEqual(turn.images, preview.images);
  assert.deepEqual(
    await page.run(`window.posted.filter((m) => m.name === "image").length`), 0,
    "neither the preview nor the turn asks the server for the image");
});

test("the turn replaces the preview without the chat moving", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  await open(page);
  await page.run(`window.kyo.draft(${JSON.stringify({ boxes: [{ id: "a", text: TEXT, marks }], etag: "e1" })})`);
  await page.run(`document.querySelector("#boxes .box .box-send").click()`);
  await page.run(`window.kyo.sent({ id: "m1" })`);
  await page.run(`window.kyo.held({ outcome: "delivered", id: "m1", held: null })`);
  const place = `(() => {
    const page = document.getElementById("page");
    const turn = [...document.querySelectorAll("#chat .turn")].at(-1);
    return { top: page.scrollTop, height: page.scrollHeight, turn: Math.round(turn.getBoundingClientRect().top) };
  })()`;
  const before = await page.run(place);
  await page.run(`window.kyo.apply(${JSON.stringify({ turns: [{ id: "t2", at: later(90), text: landed }] })})`);
  assert.deepEqual(await page.run(place), before);
});
