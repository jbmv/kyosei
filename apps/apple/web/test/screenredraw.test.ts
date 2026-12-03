// Run with `npm test`. A screen frame whose state changed alters what closes the turn still
// last, its stamp and its files card, and nothing before it (KYO-1001). The page used to lay
// the generated rows of the whole chat again on each such frame, which took 10 to 295 ms on a
// transcript of 2,436 drawn items (KYO-992). The fixtures follow the shape of a tool call and
// copy no transcript. A machine with no Chrome skips these.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { openPage, type Page } from "./chrome.ts";

let page: Page | null = null;
before(async () => { page = await openPage(); });
after(async () => { await page?.close(); });

const TURNS = 400;

function batch() {
  const turns = [];
  const tool_calls = [];
  for (let i = 0; i < TURNS; i += 1) {
    const base = Date.parse("2026-12-03T10:00:00.000Z") + i * 60_000;
    const at = (n: number) => new Date(base + n * 1000).toISOString();
    turns.push({ id: `t${i}`, at: at(0), text: `Prompt ${i}` });
    for (let k = 0; k < 4; k += 1) {
      tool_calls.push({
        call_id: `b${i}-${k}`, uuid: `ub${i}-${k}`, at: at(1 + k), name: "Bash",
        input: { command: "ls", description: `List ${i}-${k}` }, result: { text: "a", is_error: false },
      });
    }
    tool_calls.push({
      call_id: `e${i}`, uuid: `ue${i}`, at: at(6), name: "Edit",
      input: { file_path: `/w/f${i}.txt`, old_string: "a", new_string: "b" }, result: { text: "ok", is_error: false },
    });
  }
  return { reset: true, turns, tool_calls };
}

async function open(): Promise<Page> {
  const opened = page!;
  await opened.reload();
  await opened.run(`(() => {
    window.kyo.project({ project: "p", scope: "server/p" });
    window.kyo.menu({ project: "p", current: "S1", changes: null, sessions: { sessions: [
      { session_id: "S1", title: "t", live: true, first_seen: "2026-01-01T00:00:00Z", remote_control_url: null },
    ] } });
    window.kyo.apply(${JSON.stringify(batch())});
  })()`);
  return opened;
}

interface Read { items: number; generated: number; kept: number; lastStamp: number; lastCard: number; ms: number; worst: number }

test("a change of screen state redraws the last turn's stamp and files card and replaces no earlier element", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  const opened = await open();
  const result = await opened.run<Read>(`(() => {
    const generated = () => [...document.querySelectorAll("#chat > .group-head, #chat > .files, #chat > .stamp")];
    const before = generated();
    const last = document.querySelector("#chat").lastElementChild;
    const items = document.querySelectorAll("#chat *").length;
    const timings = [];
    for (let i = 0; i < 5; i += 1) {
      const t0 = performance.now();
      window.kyo.screen({ screen: { state: "working" } });
      timings.push(performance.now() - t0);
      const t1 = performance.now();
      window.kyo.screen({ screen: { state: "idle" } });
      timings.push(performance.now() - t1);
    }
    timings.sort((a, b) => a - b);
    // The last turn's two rows were laid again; every other generated row is the same node.
    const now = generated();
    const same = before.filter((node) => now.includes(node));
    const tail = (cls) => document.querySelectorAll("#chat > ." + cls).length;
    return { items, generated: before.length, kept: same.length,
      lastStamp: document.querySelector("#chat").lastElementChild.className === "stamp" ? 1 : 0,
      lastCard: tail("files"), ms: timings[Math.floor(timings.length / 2)], worst: timings[timings.length - 1] };
  })()`);
  assert.ok(result.items >= 2000, `${result.items} drawn items`);
  // Each turn has a group head, a files card and a stamp; the last turn's two rows are replaced.
  assert.equal(result.kept, result.generated - 2, "every earlier head, stamp and card is the same element");
  assert.equal(result.lastStamp, 1, "the last turn is stamped again once the session is idle");
  assert.equal(result.lastCard, TURNS, "a card for each turn, the last one included");
  // The median is asserted and the worst only printed: one call that met a collection, or a
  // machine running the whole suite beside this page, is not the redraw's own cost.
  console.log(`screen-state change on ${result.items} items: median ${result.ms.toFixed(2)} ms, worst ${result.worst.toFixed(2)} ms`);
  assert.ok(result.ms < 10, `median ${result.ms} ms`);
});

test("while the session works the last turn has no stamp and no card, and the earlier turns keep theirs", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  const opened = await open();
  const now = await opened.run<{ stamps: number; cards: number; lastIsStamp: boolean }>(`(() => {
    window.kyo.screen({ screen: { state: "working" } });
    const chat = document.querySelector("#chat");
    return { stamps: chat.querySelectorAll(":scope > .stamp").length, cards: chat.querySelectorAll(":scope > .files").length,
      lastIsStamp: chat.lastElementChild.classList.contains("stamp") };
  })()`);
  assert.equal(now.stamps, TURNS - 1);
  assert.equal(now.cards, TURNS - 1);
  assert.equal(now.lastIsStamp, false);
});
