// Run with `npm test`. A file an agent sends the person with SendUserFile is drawn in the
// conversation at its place in the turn, outside the run of tool calls, with its caption: an
// image as the image and any other file as a link by its name (KYO-993). The call names each
// file by its path on the server's machine; `kyo serve` places it in a root it serves, and the
// page fetches it through the server by that root and path, so a client on another machine
// shows it too. A file the server does not serve is named, with a sentence saying why; one that
// is no longer there says so. The fixtures follow the call's shape (files, caption, display) and
// copy no transcript. A machine with no Chrome skips these.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { openPage, type Page } from "./chrome.ts";

let page: Page | null = null;
before(async () => { page = await openPage(); });
after(async () => { await page?.close(); });

const SCRATCH = "/private/tmp/claude-501/s/1234/scratchpad";
const PIXEL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";

const served = (name: string, image = true) => ({
  given: `${SCRATCH}/${name}`, name, media_type: image ? "image/png" : "text/markdown", image,
  root: "scratch", path: name, session: "S1", state: "served", reason: null, detail: null,
});
const outside = {
  given: "/Users/someone/Desktop/elsewhere.png", name: "elsewhere.png", media_type: "image/png", image: true,
  root: null, path: null, session: null, state: "not-served", reason: "outside-every-root",
  detail: "the file is on the server's machine, outside every root kyo serve serves, so it is not served",
};
const gone = { ...served("earlier.png"), state: "gone", reason: "gone", detail: "the file is no longer on the server's machine" };

const sendCall = (id: string, at: string, files: { given: string }[], caption = "Before and after") => ({
  call_id: id, uuid: `u-${id}`, at, name: "SendUserFile",
  input: { files: files.map((file) => file.given), caption, display: "render" },
  result: { text: `Sent ${files.length} files.`, is_error: false },
});
const bash = (id: string, at: string) => ({
  call_id: id, uuid: `u-${id}`, at, name: "Bash", input: { command: "ls", description: `List ${id}` },
  result: { text: "a", is_error: false },
});

async function open(batch: unknown): Promise<Page> {
  const opened = page!;
  await opened.reload();
  await opened.run(`(() => {
    window.kyo.project({ project: "p", scope: "server/p" });
    window.kyo.menu({ project: "p", current: "S1", changes: null, sessions: { sessions: [
      { session_id: "S1", title: "t", live: true, first_seen: "2026-01-01T00:00:00Z", remote_control_url: null },
    ] } });
    window.posted.length = 0;
    window.kyo.apply(${JSON.stringify(batch)});
  })()`);
  return opened;
}

interface Card {
  cards: number; hidden: boolean; caption: string; inGroup: boolean; order: string[];
  files: { cls: string; name: string; note: string; image: string | null; link: boolean; title: string }[];
  asked: { root: string; path: string; session: string }[];
}
const read = `(() => {
  const cards = [...document.querySelectorAll("#chat .sent-files")];
  const card = cards[0];
  return {
    cards: cards.length,
    hidden: card ? card.hidden : true,
    caption: card?.querySelector(".sent-caption")?.textContent ?? "",
    inGroup: card ? card.classList.contains("tool") : false,
    order: [...document.querySelectorAll("#chat > *")].map((node) =>
      node.classList.contains("group-head") ? "group" : node.classList.contains("sent-files") ? "sent"
        : node.classList.contains("tool") ? (node.hidden ? "tool-hidden" : "tool") : node.className),
    files: card ? [...card.querySelectorAll(".sent-file")].map((item) => ({
      cls: item.className,
      name: (item.querySelector(".sent-link, .sent-name")?.textContent ?? ""),
      note: [...item.querySelectorAll(".sent-note")].map((note) => note.textContent).join(" | "),
      image: item.querySelector("img")?.getAttribute("src") ?? null,
      link: Boolean(item.querySelector("a.sent-link")),
      title: item.title,
    })) : [],
    asked: window.posted.filter((p) => p.name === "files" && p.body.want === "sent").map((p) => p.body),
  };
})()`;

test("a sent image is drawn at its place in the turn, outside the run of tool calls, with its caption", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  const shot = served("after.png");
  const opened = await open({ reset: true,
    turns: [{ id: "t1", at: "2026-12-03T10:00:00.000Z", text: "Show me." }],
    tool_calls: [
      bash("b1", "2026-12-03T10:00:01.000Z"), bash("b2", "2026-12-03T10:00:02.000Z"),
      sendCall("s1", "2026-12-03T10:00:03.000Z", [shot]),
      bash("b3", "2026-12-03T10:00:04.000Z"),
    ],
    sent_files: [{ call_id: "s1", files: [shot] }],
  });
  let now = await opened.run<Card>(read);
  assert.equal(now.cards, 1);
  assert.equal(now.hidden, false, "shown while the run of tool calls is folded");
  assert.equal(now.inGroup, false);
  assert.equal(now.caption, "Before and after");
  // The two calls before the card are one folded run, the call after it another.
  assert.deepEqual(now.order, ["turn", "group", "tool-hidden", "tool-hidden", "sent", "group", "tool-hidden", "stamp"]);
  // The page asks the server for the file by root and path, never for the path on its machine.
  assert.deepEqual(now.asked, [{ want: "sent", root: "scratch", path: "after.png", session: "S1" }]);
  assert.match(now.files[0].note, /Loading after\.png/);

  await opened.run(`window.kyo.filesSent({ root: "scratch", path: "after.png", session: "S1", status: 200,
    media_type: "image/png", text: null, data: ${JSON.stringify(PIXEL)}, error: null })`);
  now = await opened.run<Card>(read);
  assert.equal(now.files[0].image, PIXEL, "the image is the server's bytes");
  assert.equal(now.files[0].title, shot.given, "the path on the server's machine is only named");
});

test("a sent file that is not an image is a link by its name, which opens it in the Files view", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  const notes = served("notes.md", false);
  const opened = await open({ reset: true,
    tool_calls: [sendCall("s1", "2026-12-03T10:00:03.000Z", [notes], "The notes")],
    sent_files: [{ call_id: "s1", files: [notes] }],
  });
  const now = await opened.run<Card>(read);
  assert.equal(now.files[0].link, true);
  assert.equal(now.files[0].name, "notes.md");
  assert.equal(now.files[0].image, null);
  assert.deepEqual(now.asked, [], "a file that is not drawn is not fetched");
  await opened.run(`(() => {
    window.kyo.files({ project: "p", same_machine: false, mappings: [] });
    window.kyo.filesRoots({ status: 200, error: null, document: { ok: true, roots: [
      { name: "code", path: "/work/demo", served: true },
      { name: "scratch", served: true, per_session: true, sessions: ["S1"] },
    ] } });
    window.posted.length = 0;
    document.querySelector("#chat .sent-link").click();
  })()`);
  // The Files view opens on the session's scratchpad, by root and session, to show the file.
  const opening = await opened.run<{ asked: { want: string; root: string; session: string }[] }>(`({
    asked: window.posted.filter((p) => p.name === "files" && (p.body.want === "tree" || p.body.want === "blob"))
      .map((p) => ({ want: p.body.want, root: p.body.root, session: p.body.session })),
  })`);
  assert.deepEqual(opening.asked[0], { want: "tree", root: "scratch", session: "S1" });
});

test("a sent file under no served root is named with a sentence saying it is not served, and nothing is fetched", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  const opened = await open({ reset: true,
    tool_calls: [sendCall("s1", "2026-12-03T10:00:03.000Z", [outside])],
    sent_files: [{ call_id: "s1", files: [outside] }],
  });
  const now = await opened.run<Card>(read);
  assert.equal(now.cards, 1);
  assert.equal(now.files[0].name, "elsewhere.png");
  assert.match(now.files[0].cls, /not-served/);
  assert.match(now.files[0].note, /server’s machine, outside every folder kyo serve serves, so it is not shown here/);
  assert.equal(now.files[0].image, null);
  assert.deepEqual(now.asked, []);
});

test("a sent file that is gone says so, whether the server said it first or the fetch found it gone", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  const later = served("later.png");
  const opened = await open({ reset: true,
    tool_calls: [sendCall("s1", "2026-12-03T10:00:03.000Z", [gone, later])],
    sent_files: [{ call_id: "s1", files: [gone, later] }],
  });
  await opened.run(`window.kyo.filesSent({ root: "scratch", path: "later.png", session: "S1", status: 404,
    media_type: null, text: null, data: null, error: "later.png is not a file in the scratch root" })`);
  const now = await opened.run<Card>(read);
  assert.deepEqual(now.files.map((file) => [file.name, file.note]), [
    ["earlier.png", "No longer on the server’s machine."],
    ["later.png", "No longer on the server’s machine."],
  ]);
  assert.deepEqual(now.asked.map((asked) => asked.path), ["later.png"], "a file known to be gone is not fetched");
});

test("a sent file of an ended session is drawn in the History reader among its prompts and replies", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  const opened = page!;
  await opened.reload();
  const old = { ...served("old.png"), given: `${SCRATCH}/old.png`, session: "S0" };
  await opened.run(`(() => {
    window.kyo.project({ project: "p", scope: "server/p" });
    window.kyo.menu({ project: "p", current: "S1", changes: null, sessions: { sessions: [
      { session_id: "S1", title: "Fresh", live: true, first_seen: "2026-01-02T00:00:00Z", remote_control_url: null, prompts: 0 },
      { session_id: "S0", title: "Earlier", live: false, first_seen: "2026-01-01T00:00:00Z", remote_control_url: null, prompts: 1 },
    ] } });
    window.kyo.apply({ reset: true, turns: [], replies: [] });
  })()`);
  await opened.run(`document.querySelector('#view-items [data-view-item="history"]').click()`);
  await opened.run(`document.querySelector('#history-sessions [data-session="S0"]').click()`);
  const document_ = {
    turns: [{ id: "u0", at: "2026-01-01T00:00:00Z", text: "An old prompt." }],
    replies: [{ message_id: "m0", uuid: "x0", at: "2026-01-01T00:00:05Z", text: "The reply after the picture." }],
    tool_calls: [sendCall("s0", "2026-01-01T00:00:02Z", [old], "The old screen")],
    sent_files: [{ call_id: "s0", files: [old] }],
  };
  const reader = await opened.run<{ order: string[]; caption: string; asked: unknown[] }>(`(() => {
    const ask = window.posted.filter((p) => p.name === "history" && p.body.want === "turns").pop().body.ask;
    window.kyo.historyTurns({ ask, session: "S0", status: 200, document: ${JSON.stringify(document_)} });
    return {
      order: [...document.querySelectorAll("#history-reader > *")].map((node) =>
        node.classList.contains("sent-files") ? "sent" : node.dataset.hkey ?? node.className),
      caption: document.querySelector("#history-reader .sent-caption")?.textContent ?? "",
      asked: window.posted.filter((p) => p.name === "files" && p.body.want === "sent").map((p) => p.body),
    };
  })()`);
  assert.deepEqual(reader.order, ["t:u0", "sent", "r:m0"]);
  assert.equal(reader.caption, "The old screen");
  assert.deepEqual(reader.asked, [{ want: "sent", root: "scratch", path: "old.png", session: "S0" }],
    "the ended session's own scratchpad, named by its session");
});
