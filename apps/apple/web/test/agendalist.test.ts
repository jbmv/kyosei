// Run with `npm test`. The session list's bubble as a web view paints it (KYO-781): the
// person's open items, their add field (KYO-781.c3), a divider, the orchestrator's, and the checked items behind a control
// that states their count. A machine with no Chrome skips these.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { openPage, type Page } from "./chrome.ts";

let page: Page | null = null;
before(async () => { page = await openPage(); });
after(async () => { await page?.close(); });

const ITEMS = [
  { id: "o1", text: "accept 1", author: "orchestrator", checked: false },
  { id: "p1", text: "mine 1", author: "person", checked: false },
  { id: "o2", text: "accept 2", author: "orchestrator", checked: true },
  { id: "p2", text: "mine 2", author: "person", checked: true },
  { id: "p3", text: "mine 3", author: "person", checked: false },
];

async function open(skip: (reason: string) => void): Promise<Page | null> {
  if (!page) { skip("no Chrome"); return null; }
  await page.reload();
  await page.run(`(() => {
    window.kyo.project({ project: "p", scope: "server/p" });
    window.kyo.menu({ project: "p", current: "S1", changes: null, sessions: { sessions: [
      { session_id: "S1", title: "t", live: true, first_seen: "2026-01-01T00:00:00Z", remote_control_url: null },
    ] } });
    window.kyo.agenda({ state: "shown", session_id: "S1", items: ${JSON.stringify(ITEMS)}, etag: '"e"' });
  })()`);
  return page;
}

const painted = (p: Page) => p.run<string[]>(`[...document.querySelectorAll("#agenda-items > li")].map((li) =>
  li.classList.contains("agenda-divider") ? "---" : li.classList.contains("agenda-add-row") ? "+" : li.dataset.id)`);
const control = (p: Page) => p.run<{ hidden: boolean; text: string }>(`(() => {
  const c = document.getElementById("agenda-completed"); return { hidden: c.hidden, text: c.textContent }; })()`);

test("the person's open items, a divider, then the orchestrator's; checked ones are hidden", async (t) => {
  const p = await open((r) => t.skip(r));
  if (!p) return;
  assert.deepEqual(await painted(p), ["p1", "p3", "+", "---", "o1"]);
  assert.deepEqual(await control(p), { hidden: false, text: "Show completed (2)" });
});

test("showing completed keeps the two groups, and hiding returns", async (t) => {
  const p = await open((r) => t.skip(r));
  if (!p) return;
  await p.run(`document.getElementById("agenda-completed").click()`);
  assert.deepEqual(await painted(p), ["p1", "p3", "p2", "+", "---", "o1", "o2"]);
  assert.deepEqual(await control(p), { hidden: false, text: "Hide completed (2)" });
  await p.run(`document.getElementById("agenda-completed").click()`);
  assert.deepEqual(await painted(p), ["p1", "p3", "+", "---", "o1"]);
});

test("no divider with one group, and no control with nothing checked", async (t) => {
  const p = await open((r) => t.skip(r));
  if (!p) return;
  await p.run(`window.kyo.agenda({ state: "shown", session_id: "S1", etag: '"f"',
    items: ${JSON.stringify(ITEMS.filter((i) => i.author === "person" && !i.checked))} })`);
  assert.deepEqual(await painted(p), ["p1", "p3", "+"]);
  assert.equal((await control(p)).hidden, true);
});

// 2026-11-13: an item typed and left is added, as Return adds it, so it is not forgotten.
test("leaving the add field with words in it adds them, and leaving it empty adds nothing", async (t) => {
  const p = await open((r) => t.skip(r));
  if (!p) return;
  const adds = () => p.run<string[]>(`window.posted.filter((m) => m.name === "saveAgenda")
    .map((m) => m.body.items.map((i) => i.text).join("|"))`);
  // The page is not the focused window under test, which the field's blur would otherwise read
  // as the person switching to another app.
  await p.run(`document.hasFocus = () => true; window.posted = []`);
  await p.run(`(() => { const f = document.getElementById("agenda-add"); f.focus(); f.blur(); })()`);
  assert.deepEqual(await adds(), []);
  await p.run(`(() => { const f = document.getElementById("agenda-add"); f.focus(); f.value = "new one"; f.blur(); })()`);
  const saved = await adds();
  assert.equal(saved.length, 1);
  assert.ok(saved[0].includes("new one"), saved[0]);
  // A redraw while typing moves the field; that is not leaving it.
  await p.run(`window.posted = []`);
  await p.run(`(() => { const f = document.getElementById("agenda-add"); f.value = "typing"; f.focus();
    window.kyo.agenda({ state: "shown", session_id: "S1", items: ${JSON.stringify(ITEMS)}, etag: '"g"' }); })()`);
  assert.deepEqual(await adds(), []);
});

test("the add field takes the row's width", async (t) => {
  const p = await open((r) => t.skip(r));
  if (!p) return;
  const widths = await p.run<{ field: number; row: number }>(`(() => ({
    field: document.getElementById("agenda-add").getBoundingClientRect().width,
    row: document.querySelector(".agenda-add-row").getBoundingClientRect().width }))()`);
  assert.ok(widths.row > 0 && widths.field >= widths.row - 22, JSON.stringify(widths));
});

// ---- KYO-996: an item anchored to a place in the chat, the History reader, a record or a file

const REPLY = "First sentence of the reply. Second sentence of it.";

/** The list above, and a chat of one reply in S1, which is followed; S0 has ended. */
async function openChat(skip: (reason: string) => void, items: object[] = ITEMS): Promise<Page | null> {
  if (!page) { skip("no Chrome"); return null; }
  await page.reload();
  await page.run(`(() => {
    window.kyo.project({ project: "p", scope: "server/p" });
    window.kyo.menu({ project: "p", current: "S1", changes: null, sessions: { sessions: [
      { session_id: "S1", title: "t", live: true, first_seen: "2026-01-02T00:00:00Z", remote_control_url: null, prompts: 1 },
      { session_id: "S0", title: "Earlier", live: false, first_seen: "2026-01-01T00:00:00Z", remote_control_url: null, prompts: 1 },
    ] } });
    window.kyo.apply({ reset: true,
      turns: [{ id: "u1", at: "2026-01-01T00:00:00Z", text: "A prompt." }],
      replies: [{ message_id: "m1", uuid: "x1", at: "2026-01-01T00:00:01Z", text: ${JSON.stringify(REPLY)} }] });
    window.kyo.agenda({ state: "shown", session_id: "S1", items: ${JSON.stringify(items)}, etag: '"e"' });
    window.posted = [];
  })()`);
  return page;
}

/** The items of the last save the page posted, by id: each one's anchor, or null. */
const savedAnchors = (p: Page) => p.run<Record<string, unknown>>(`(() => {
  const saves = window.posted.filter((m) => m.name === "saveAgenda");
  if (!saves.length) return {};
  return Object.fromEntries(saves.at(-1).body.items.map((i) => [i.id, i.anchor ?? null]));
})()`);

/** A pointer at the middle of a word of an element, found in the page. */
const pointAt = (selector: string, word: string) => `(() => {
  const holder = document.querySelector(${JSON.stringify(selector)});
  const walker = document.createTreeWalker(holder, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const at = node.data.indexOf(${JSON.stringify(word)});
    if (at < 0) continue;
    const range = document.createRange();
    range.setStart(node, at);
    range.setEnd(node, at + ${word.length});
    const box = range.getBoundingClientRect();
    return { x: box.left + box.width / 2, y: box.top + box.height / 2 };
  }
  return null;
})()`;

test("a right-click in the chat offers the person's open reminders, and one anchors to the place (KYO-996.c1)", async (t) => {
  const p = await openChat((r) => t.skip(r));
  if (!p) return;
  const entries = await p.run<string[]>(`(() => {
    const target = document.querySelector("#chat .reply p");
    const box = target.getBoundingClientRect();
    target.dispatchEvent(new MouseEvent("contextmenu",
      { bubbles: true, cancelable: true, clientX: box.left + 20, clientY: box.top + box.height / 2 }));
    return [...document.querySelectorAll("#anchor-menu > *")].map((e) => e.textContent);
  })()`);
  const at = entries.indexOf("Anchor a reminder");
  assert.ok(at > 0, JSON.stringify(entries));
  // The person's unchecked items, and neither a checked one nor the orchestrator's.
  assert.deepEqual(entries.slice(at + 1), ["mine 1", "mine 3"]);
  await p.run(`[...document.querySelectorAll("#anchor-menu .anchor-reminder")].find((e) => e.textContent === "mine 3").click()`);
  const saved = await savedAnchors(p);
  assert.deepEqual(saved.p3, {
    kind: "anchor", key: "r:m1", session: "S1", start: 0, end: 28, words: "First sentence of the reply.", exact: true,
  });
  assert.equal(saved.p1, null);
  assert.equal(saved.o1, null, "the orchestrator's item is sent as it was read");
  assert.equal(await p.run(`!!document.getElementById("anchor-menu")?.isConnected`), false);
});

test("an item's anchor button starts anchor mode, and a press in the chat anchors the item (KYO-996.c1)", async (t) => {
  const p = await openChat((r) => t.skip(r));
  if (!p) return;
  const buttons = await p.run<string[]>(`[...document.querySelectorAll("#agenda-items .agenda-anchor-add")]
    .map((b) => b.closest(".agenda-item").dataset.id)`);
  assert.deepEqual(buttons, ["p1", "p3"], "the person's items have the button, the orchestrator's not");
  await p.run(`document.querySelector('#agenda-items [data-id="p1"] .agenda-anchor-add').click()`);
  assert.equal(await p.run(`document.body.classList.contains("anchor-mode")`), true);
  const point = (await p.run<{ x: number; y: number }>(pointAt("#chat .reply", "Second")))!;
  await p.run(`(() => {
    const target = document.elementFromPoint(${point.x}, ${point.y});
    const at = { bubbles: true, cancelable: true, button: 0, clientX: ${point.x}, clientY: ${point.y} };
    target.dispatchEvent(new MouseEvent("mousedown", at));
    target.dispatchEvent(new MouseEvent("mouseup", at));
    target.dispatchEvent(new MouseEvent("click", at));
  })()`);
  assert.equal(await p.run(`document.body.classList.contains("anchor-mode")`), false, "the press ends the mode");
  const saved = await savedAnchors(p);
  assert.deepEqual(saved.p1, {
    kind: "anchor", key: "r:m1", session: "S1", start: 29, end: 51, words: "Second sentence of it.", exact: true,
  });
  // No paragraph of a prompt took it.
  assert.equal(await p.run(`document.querySelectorAll("#boxes .mark.held").length`), 0);
  // Pressing the button again while in the mode gives the mode up; so does Escape.
  await p.run(`document.querySelector('#agenda-items [data-id="p3"] .agenda-anchor-add').click()`);
  await p.run(`(() => {
    const button = document.querySelector('#agenda-items [data-id="p3"] .agenda-anchor-add');
    const box = button.getBoundingClientRect();
    const at = { bubbles: true, cancelable: true, button: 0, clientX: box.left + 2, clientY: box.top + 2 };
    button.dispatchEvent(new MouseEvent("mousedown", at));
    button.dispatchEvent(new MouseEvent("mouseup", at));
  })()`);
  assert.equal(await p.run(`document.body.classList.contains("anchor-mode")`), false);
});

const anchoredItems = [
  { id: "p1", text: "mine 1", author: "person", checked: false,
    anchor: { kind: "anchor", key: "r:m1", session: "S1", start: 29, end: 51, words: "Second sentence of it.", exact: true } },
  { id: "p2", text: "carried", author: "person", checked: false,
    anchor: { kind: "anchor", key: "r:m0", session: "S0", start: 0, end: 10, words: "An old reply", exact: true } },
  { id: "p3", text: "a file", author: "person", checked: false,
    anchor: { kind: "path", root: "code", path: "docs/guide/README.md", lines: [3, 4], words: "the guide" } },
  { id: "o1", text: "accept 1", author: "orchestrator", checked: false },
];

test("an anchored item shows its anchor, and a press opens the place in the chat (KYO-996.c2)", async (t) => {
  const p = await openChat((r) => t.skip(r), anchoredItems);
  if (!p) return;
  const chips = await p.run<{ id: string; words: string; gone: boolean }[]>(`[...document.querySelectorAll("#agenda-items .agenda-anchor")]
    .map((c) => ({ id: c.closest(".agenda-item").dataset.id, words: c.querySelector(".mark-anchor").textContent, gone: c.classList.contains("gone") }))`);
  assert.deepEqual(chips, [
    { id: "p1", words: "Second sentence of it.", gone: false },
    { id: "p2", words: "An old reply", gone: true },
    { id: "p3", words: "the guide", gone: false },
  ]);
  await p.run(`document.querySelector('#agenda-items [data-id="p1"] .agenda-anchor .mark-anchor').click()`);
  const revealed = await p.run<string[]>(`[...document.querySelectorAll("#chat .revealed")].map((e) => e.textContent)`);
  assert.deepEqual(revealed, [REPLY]);
});

test("an anchor to a session that has ended, as a carried item holds, opens History there (KYO-996.c2, c3)", async (t) => {
  const p = await openChat((r) => t.skip(r), anchoredItems);
  if (!p) return;
  const title = await p.run<string>(`document.querySelector('#agenda-items [data-id="p2"] .agenda-anchor .mark-anchor').title`);
  assert.match(title, /session that has ended/);
  await p.run(`window.posted = []; document.querySelector('#agenda-items [data-id="p2"] .agenda-anchor .mark-anchor').click()`);
  const asked = await p.run<{ view: boolean; wants: unknown[] }>(`({
    view: !document.getElementById("view-history").hidden,
    wants: window.posted.filter((m) => m.name === "history" && m.body.want === "turns").map((m) => m.body.session),
  })`);
  assert.deepEqual(asked, { view: true, wants: ["S0"] });
});

test("an anchor to a file opens it in Files, and the × takes the anchor away (KYO-996.c2)", async (t) => {
  const p = await openChat((r) => t.skip(r), anchoredItems);
  if (!p) return;
  await p.run(`window.posted = []; document.querySelector('#agenda-items [data-id="p3"] .agenda-anchor .mark-anchor').click()`);
  const opened = await p.run<{ view: boolean; asked: boolean }>(`({
    view: !document.getElementById("view-files").hidden,
    asked: window.posted.some((m) => JSON.stringify(m.body ?? {}).includes("docs/guide/README.md")),
  })`);
  assert.deepEqual(opened, { view: true, asked: true });
  await p.run(`window.posted = []; document.querySelector('#agenda-items [data-id="p3"] .agenda-anchor .mark-remove').click()`);
  const saved = await savedAnchors(p);
  assert.equal(saved.p3, null);
  assert.deepEqual(saved.p1, anchoredItems[0].anchor, "the other items keep theirs");
});
