// Run with `npm test`. A path in a reply under the scratchpad directory of the session the
// reply is in is asked of the server with that session, so the server can place it in the
// session's Scratch root (KYO-998). The chat asks with the followed session, the History
// reader with the session it reads. A machine with no Chrome skips these.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { META, SHIFT, openPage, type Page } from "./chrome.ts";
import { answerOf, pathKey } from "../src/files.ts";

let page: Page | null = null;
before(async () => { page = await openPage(); });
after(async () => { await page?.close(); });

const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));
const SHOT = "/private/tmp/claude-501/s/abc/scratchpad/shots/after.png";

const placed = (session: string) => ({
  ok: true, found: true, given: SHOT, root: "scratch", session, path: "shots/after.png", line: null,
  name: "after.png", type: "file", media_type: "image/png", size: 4, text: false, mtime_ns: 1,
});

test("an answer keeps the session of the scratchpad that holds the file, and the key tells sessions apart", () => {
  const answer = answerOf(SHOT, placed("S1"));
  assert.equal(answer?.kind === "file" && answer.session, "S1");
  assert.notEqual(pathKey(SHOT, "S1"), pathKey(SHOT, "S2"));
  assert.equal(pathKey(SHOT, null), SHOT);
});

async function start(p: Page): Promise<void> {
  await p.reload();
  await p.run(`(() => {
    window.kyo.project({ project: "p", scope: "server/p" });
    window.kyo.menu({ project: "p", current: "S1", changes: null, sessions: { sessions: [
      { session_id: "S1", title: "Today", live: true, first_seen: "2026-01-01T00:00:00Z", remote_control_url: null, prompts: 1 },
      { session_id: "S0", title: "Earlier", live: false, first_seen: "2025-12-31T00:00:00Z", remote_control_url: null, prompts: 1 },
    ] } });
    window.kyo.apply({ reset: true,
      replies: [{ message_id: "msg_1", uuid: "x-1", at: "2026-01-01T00:00:01Z", text: "Saved \`${SHOT}\` for you." }] });
  })()`);
  await wait(100);
}

test("a path in the chat is asked with the session the chat follows", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  await start(page);
  const asked = await page.run<{ given: string; session: string | null }[]>(
    `window.posted.filter((p) => p.body.want === "resolve").map((p) => ({ given: p.body.given, session: p.body.session }))`);
  assert.deepEqual(asked, [{ given: SHOT, session: "S1" }]);
  await page.run(`window.kyo.filesResolved({ given: ${JSON.stringify(SHOT)}, session: "S1", status: 200, document: ${JSON.stringify(placed("S1"))} })`);
  await wait(100);
  const link = await page.run<string | null>(
    `document.querySelector("#chat a.path-link")?.dataset.session ?? null`);
  assert.equal(link, "S1");
});

test("the session named with clear places a path drawn before the menu arrives", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  await page.reload();
  // The app's own order on turning to a session: clear, the turns, and only then the menu.
  await page.run(`(() => {
    window.kyo.project({ project: "p", scope: "server/p" });
    window.kyo.clear("S1");
    window.kyo.apply({ reset: true,
      replies: [{ message_id: "msg_1", uuid: "x-1", at: "2026-01-01T00:00:01Z", text: "Saved \`${SHOT}\` for you." }] });
  })()`);
  await wait(100);
  const asked = await page.run<{ given: string; session: string | null }[]>(
    `window.posted.filter((p) => p.body.want === "resolve").map((p) => ({ given: p.body.given, session: p.body.session }))`);
  assert.deepEqual(asked, [{ given: SHOT, session: "S1" }]);
});

test("a path in the History reader is asked with the session read, not the followed one", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  await start(page);
  await page.press("f", META | SHIFT);
  await page.run(`window.posted.length = 0`);
  await page.type("saved");
  await wait(450);
  await page.run(`(() => {
    const ask = window.posted.filter((p) => p.name === "history").pop().body.ask;
    window.kyo.historySearched({ ask, status: 200, document: { ok: true, more: false, cursor: null, results: [
      { project: "p", session_id: "S0", message: "x-0", message_id: "msg_0", role: "assistant",
        at: "2025-12-31T00:00:01Z", matches: 1, excerpt: [{ text: "Saved", match: true }] } ] } });
    document.querySelector("#history-results [data-group]").click();
    window.posted.length = 0;
    document.querySelector('#history-results [data-result="0"]').click();
  })()`);
  await page.run(`(() => {
    const ask = window.posted.filter((p) => p.body.want === "turns").pop().body.ask;
    window.kyo.historyTurns({ ask, session: "S0", status: 200, document: { turns: [],
      replies: [{ message_id: "msg_0", uuid: "x-0", at: "2025-12-31T00:00:01Z", text: "Saved \`${SHOT}\` for you." }],
      tool_calls: [] } });
  })()`);
  await wait(100);
  const asked = await page.run<{ session: string | null }[]>(
    `window.posted.filter((p) => p.body.want === "resolve").map((p) => ({ session: p.body.session }))`);
  assert.deepEqual(asked, [{ session: "S0" }]);
});
