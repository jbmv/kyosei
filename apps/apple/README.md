# Kyosei for Apple platforms

A native Mac app for working with the Claude Code sessions of a Kyosei project. It is a
client of `kyo serve`, built for the maintainer's own devices and the current macOS. A client
displays what the server returns and holds no store logic. The server's routes are described
in
[`docs/reference/topics/serve-and-desktop.md`](../../docs/reference/topics/serve-and-desktop.md).

## What the app adds to a session

The app draws a session's conversation as rendered markdown and sends prompts to it through
the server, which types them into the session's pane. Beside the conversation it shows the
project's records, files and configuration, and a terminal on the pane. To a session run in a terminal it
adds the following.

- **Anchors.** A paragraph of a prompt can be anchored to a place: a sentence or a selection
  in a reply or an earlier prompt, a record or an element of one, such as a criterion or
  a gate, or lines of a file. A right-click on the place offers Anchor. When the prompt is delivered,
  the server types a line above the paragraph that names the place and quotes its first
  words, so the agent reads which passage the paragraph is about. A place in the conversation
  stays highlighted after the prompt is sent.
- **Tags.** A paragraph can also carry tags. At delivery the server files each anchored or
  tagged paragraph in the store as a note, with its text, anchors and tags, and
  `kyo notes list --tag` later finds what the person wrote on a subject. A tag is not typed
  to the agent. The tag field applies the server's rule (1 to 64 characters, no space or
  comma) as it is typed and says why when it takes nothing; a tag kept in an older draft that
  the server would refuse is marked invalid on its chip.
- **Attachments.** A file or a pasted image can be attached to a paragraph. The server saves
  it on the machine the session runs on and types its path above the paragraph.
- **The session's task list.** A session has one list that the person and the
  orchestrator both write, and between sessions the app shows the last session's. The person keeps reminders on it in the app, above the composer,
  and the orchestrator keeps its plan there with `kyo agenda`. The hooks print the unchecked
  items into the session on each prompt and name the person's at each stop. A record id of
  the project in an item, with or without a criterion or gate suffix, is drawn as a link that
  opens Records at that record; the collapsed list's lines stay text.
- **Drafts kept on the server.** The server saves the unsent prompts of each session and of
  the project. A prompt written on one device appears on another while both are open, a
  prompt sent from one leaves the other, and one written while no session runs is carried
  into the next session.
- **Held prompts.** A prompt sent while the agent is in a turn is held by the server and
  delivered when the session's screen is idle. Until then it can be taken back or sent at
  once.
- **The preview of a sent prompt.** A prompt sent to an idle session is drawn at once, dimmed,
  before the session's transcript has it. The preview is built with the functions that draw
  the turn when it lands: the paths in its words are linked, the record and file anchors held
  on its paragraphs are drawn as the chips of the turn, and an image attached in the composer
  is drawn from the bytes the composer already holds, with no request to the server. A chip's
  words are those the composer held, so a selection inside an anchored file shows as the
  anchor's first words until the turn lands.

All of these need a device token with the `send` permission, and anchors and tags need
`notes` as well; [Running it](#running-it) describes the token. The sections below describe
how the app draws each and where its code is.

## Layout of the source

<!-- governs:
- apps/apple/Package.swift
- apps/apple/Sources/KyoseiClient/SealKeyItem.swift
- apps/apple/Sources/KyoseiClient/ServeClient.swift
- apps/apple/Sources/KyoseiMac/App.swift
- apps/apple/Sources/KyoseiMac/SessionFeed.swift
- apps/apple/web/build.mjs
- apps/apple/web/static/chat.css
- apps/apple/web/src/pipeline.ts
- apps/apple/web/src/marks.ts
- apps/apple/web/src/tags.ts
- apps/apple/web/src/emphasis.ts
- apps/apple/web/src/chipwords.ts
- apps/apple/web/src/sending.ts
- apps/apple/web/src/agents.ts
- apps/apple/web/src/start.ts
- apps/apple/web/src/terminal.ts
- apps/apple/web/src/history.ts
- apps/apple/web/src/editor.ts
-->

`Sources/KyoseiClient` holds the code that does not draw: requests to the server and the
parsing of its event stream, with tests in `Tests/`. `Sources/KyoseiMac` holds the views.
`web/` is the markdown renderer shown in a web view. It is adapted from
[MDHero](https://github.com/vaibhav-kakde-in/mdhero), whose MIT licence is kept in
`web/LICENSE-mdhero`.

The terminal drawer is [xterm.js](https://github.com/xtermjs/xterm.js), whose MIT licence is
kept in `web/LICENSE-xterm` and copied into the app beside the renderer.

Each box of the composer is an editor built on [CodeMirror 6](https://codemirror.net/), whose
MIT licence, with the notices of the packages it brings, is kept in `web/LICENSE-codemirror`
and copied into the app beside the renderer.

The files that the later sections do not name, with what each holds:

| File | What it holds |
|---|---|
| `Package.swift` | the package: the `KyoseiClient` library, the `KyoseiMac` executable and a test target for each |
| `Sources/KyoseiClient/ServeClient.swift` | the requests to `kyo serve`, the connections they are sent on, the parser of its event stream, and the follower that reconnects a session's stream |
| `Sources/KyoseiClient/ConnectionLog.swift` | the connection log, described under "The connection and its log" |
| `Sources/KyoseiMac/SystemWatch.swift` | the watch of the machine's sleep and wake and of its network path, which writes each to the connection log and starts the feed's reads again |
| `Sources/KyoseiClient/SealKeyItem.swift` | the seal key as a synchronizable keychain item, and the `seal-key` mode's contract with `kyo` |
| `Sources/KyoseiMac/App.swift` | the executable's entry, which is the `seal-key` mode or the app; the application delegate, the one window, the File menu's Projects… item and the Settings scene. In a check build the entry first refuses a launch that names no test server and puts the build's own pasteboard in the general one's place, and the delegate starts the app as an accessory app and starts the check channel |
| `web/build.mjs` | the build of the page into the app's resources, which are not committed |
| `web/static/chat.css` | the page's styles |
| `web/src/config.ts` | the Config view's logic: sections and rows made from the two served documents, the control each editable row has, the reasons a control is disabled, and what a write's answer comes to |
| `web/src/pipeline.ts` | the markdown renderer adapted from MDHero |
| `web/src/marks.ts` | which line of a prompt each anchor or tag belongs to while the text is edited, the places in records and files an anchor names, and what a sent anchor's chip says when its place has changed |
| `web/src/tags.ts` | the rule a tag must meet, which `web/test/tagfield.test.ts` checks against the server's |
| `web/src/chipwords.ts` | the words an anchor's chip quotes, drawn as inline markdown |
| `web/src/emphasis.ts` | the inline emphasis (`*italic*`, `**bold**`, `` `code` ``) read from a line of the person's prompt, with every marker kept in the text (KYO-967), and the same runs as offsets into a line, which a box draws from (KYO-975) |
| `web/src/sending.ts` | the gate through which one press of Send posts a prompt once |
| `web/src/agents.ts` | how a subagent is named under the composer and in the side panel |
| `web/src/start.ts` | the Start orchestrator panel: when it is offered and what it says |
| `web/src/terminal.ts` | the terminal drawer's sizes and the bytes of a stream's frame |
| `web/src/history.ts` | the list of places shown, and the position in it, that the Files and Records views step back and forward through |
| `web/src/editor.ts` | a composer box's editor on CodeMirror: the marks each line holds and their undo steps, the marks gutter, the hanging indent of wrapped rows, the indent guides, heading rules and horizontal rules, the lines beside a heading's section, the folded sections and their gutter, the list keys, paste and drop, and the marks of a cut line that follow it on paste; tested through `web/test/editor-page.ts` |

`Sources/KyoseiMac/SessionFeed.swift` holds the window's state and every exchange between the
page and the server, `Sources/KyoseiMac/ChatView.swift` holds the web view and the status
bar, and `web/src/chat.ts` is the page, which draws the chat, the composer and each view from
the frames the app hands it. The sections below name the parts of these three that they
describe.

## Projects

<!-- governs:
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#toggleProjectList
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#choose
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#sendProjects
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#projects
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#readProjects
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#readLiveSessions
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#sendMenu
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#sidePanelList
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#followProjects
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#verifyProject
- apps/apple/web/src/projects.ts
- apps/apple/web/src/chat.ts#projectRows
- apps/apple/web/src/chat.ts#chooseProject
- apps/apple/web/src/chat.ts#drawProjects
- apps/apple/web/src/chat.ts#openProjects
- apps/apple/web/src/chat.ts#closeProjects
- apps/apple/web/src/chat.ts#toggleProjectList
- apps/apple/web/src/chat.ts#focusProject
-->

The window shows one project at a time. The bar above the top bar begins with a dropdown that
names it and lists every project the server serves (`GET /v1/projects`); a project whose store
cannot be opened is listed with the server's reason and cannot be chosen. Choosing a project
turns the window to it: the chat, the side panel, Records, Files and the status bar are then
that project's. After the dropdown the bar holds a link for each project that has a live session
in a pane, which turns the window to that project and follows that session. The app reads the
live sessions of every project in one request every five seconds (`GET /v1/live-sessions`,
KYO-1002), and the list of projects every thirty and whenever the dropdown is opened. A server
started before that route existed answers it 404; the app then reads each project's session
list in turn, as it did before, and asks for the route again when it next reads the list of
projects.

The side panel's list of the project's sessions takes its live rows from that same request,
and is redrawn when they change (KYO-1009). Its rows for sessions that are not live come from
the project's own session list, which the app reads when a session starts or ends and
otherwise every thirty seconds; the changes of the followed session are read every ten
seconds, and at once when another session is followed. Against a server without the route, or
while a read of it fails, the app reads the session list every five seconds.

The app opens on the project it last showed. On a first run, or when the server no longer
lists that project, it shows the list of projects in place of the chat. The logic is in
`web/src/projects.ts`, and the switch is `SessionFeed.open`. File > Projects… (Command-O)
shows that list in place of everything under the top bar (KYO-766), and choosing it again
returns to the project the window was showing.

### Drafts of unsent prompts

<!-- governs:
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#DraftPlace
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#draftPath
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#loadDraft
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#draftChanged
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#handDraft
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#saveDraft
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#settleDraftBeforeQuit
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#sendPendingDraft
- apps/apple/Sources/KyoseiClient/DraftSettlement.swift
- apps/apple/web/src/drafts.ts
- apps/apple/web/src/projects.ts
- apps/apple/web/src/chat.ts#savedBox
- apps/apple/web/src/chat.ts#currentBoxes
- apps/apple/web/src/chat.ts#agreedWith
- apps/apple/web/src/chat.ts#applyBoxes
- apps/apple/web/src/chat.ts#keepCurrent
- apps/apple/web/src/chat.ts#flushDraft
- apps/apple/web/src/chat.ts#draftSave
- apps/apple/web/src/chat.ts#adoptShelf
- apps/apple/web/src/chat.ts#remember
- apps/apple/web/src/chat.ts#showTexts
-->

The composer's unsent prompts belong to the project they were written in. The server keeps a
draft for each session and one for the project (KYO-763). The app reads and saves the
followed session's draft while that session is live, and the project's draft when the
project has no session or the followed session has ended, so a prompt written between
sessions is found on any device that opens the project. The server moves the prompts between
the two: an ended session's go to the project's draft, and a new session's first read takes
them. The app learns that the followed session has ended from the session list it reads every
five seconds, and then reads the project's draft in place of what the window holds, so that
the copy another device saved last is the one shown. A save that is waiting is sent before
the composer turns from one draft to another, and the next draft is read 300 ms later. What
is typed in that interval, as it is when a person types just after a session has started,
is held by neither draft; the page merges it with the next draft as an edit made in this
window, by the merge described below, and saves it there (KYO-990). The page also keeps each project's prompts in
its own storage, under the server and the project, which is all a device with no token has.

A draft saved on another device is shown without reopening anything (KYO-798). The server
announces a save of the session's draft on the session's event stream and a save of the
project's on the project's, both of which the app already follows. `SessionFeed.swift` reads
the draft when the etag announced is not one it holds, and hands it to the page. Every box
has an id that all devices and the server share, and the page merges by it
(`web/src/drafts.ts`). A box not edited in this window follows the server: it takes words
typed elsewhere, and it leaves when it was sent or deleted elsewhere. A box holding edits
the server has not acknowledged keeps them. If the same box was edited on the other device
too, that version is added after it, and a line under the composer says that both were kept.
The merged draft is then saved, which brings the other device to the same boxes. The same
merge runs when the server refuses a save as stale. The page learns what the server holds
from the app's answer to each save, and a box that already shows what is wanted is left in
place, so the caret and the box's undo history stay.

A quit waits for the last save (KYO-782). The page saves after a pause in typing, so the app
asks it for a save still waiting, makes that save, and waits up to two seconds for the
server's acknowledgement before the process ends. Prompts the server has not acknowledged by
then are kept in the app's defaults with their server and project, replace the server's draft
in the composer when that project's draft is next read, and are forgotten once a save has
been acknowledged. The wait and the kept prompts are `settleDraft` and `KeptDraft` in
`Sources/KyoseiClient/DraftSettlement.swift`.

A prompt carried into a later session keeps its tags, attachments and anchors. An attachment
is kept by the box as its id and thumbnail, and its file stays under the session it was
attached in; the server finds the file there when the prompt is sent from a later session
(KYO-920). An anchor made
in a session other than the one shown is sent as its line of words, which the server reads
from the session the anchor names. Its chip in the composer is drawn with a dashed outline,
since the chat on screen has no place for it, and a press on it opens that session in the
History reader at the anchored passage (KYO-972). The choice
of draft is `DraftPlace` in `SessionFeed.swift`, and the page's part is in `web/src/projects.ts`.

### The prompt and the scratchpads

<!-- governs:
- apps/apple/web/src/chat.ts#ensureMain
- apps/apple/web/src/chat.ts#createPrompt
- apps/apple/web/src/chat.ts#sendToPrompt
- apps/apple/web/src/chat.ts#scratchOf
- apps/apple/web/src/drafts.ts#Scratch
-->

The composer has one prompt, its last box, which is the only box sent (KYO-903): Send and
Command-Return send it, and an empty one takes its place after a send or a delete.
Command-Return with the caret in a scratchpad sends nothing (KYO-904). It stands at the foot
of the composer; the room it takes is set as described in "The composer's sections" below.

Each box is an editor built by `web/src/editor.ts` on CodeMirror (KYO-910), whose document is
the text as typed; what is saved and sent is that text. The page keeps each box's id, its
scratchpad and its pastes beside its editor, and reads its text, caret and marks from the
editor's state. The editor is as tall as its text, and it scrolls the caret's line into view
by the least that shows it. Tab and Shift-Tab, and
Command-] and Command-[, indent and outdent the lines the caret or the selection touches and
keep the caret in the box (KYO-905). Return continues a list and ends it on an empty item.
The page's tests read and set a box through `window.kyo.composer`.

A right-click in a box's gutter opens the panel of the paragraph under the pointer, as a press
on its mark does, in the prompt and in a scratchpad alike (KYO-911). Besides the paragraph's
tags, attachments and anchors, the panel holds Indent and Outdent, which move the paragraph
and the lines nested under it as Tab and Shift-Tab move a selection of those lines, each press
one step of the box's undo, and leave the caret where it was. Outdent is disabled when none of
those lines is indented. On a line that can fold the panel also holds Fold, or Unfold on a
folded one, which acts as Command-Option-[ and Command-Option-] do at the caret. The panel
stays open after each of these, so that a second press acts again.

The boxes above it are scratchpads, for notes kept while a prompt is not ready. A line reading
'Create scratchpad…', under the scratchpads and alone when there are none, adds one, with the caret
in its text, on a press or on Return when it has the focus (KYO-971). A scratchpad's head shows the first line of its text that
holds words (KYO-917), which is edited in the text and cannot be edited in the head. One
scratchpad is open at a time and the others are collapsed to their heads (KYO-936): putting
the caret in one, or adding one with that line, opens it and collapses the rest, a press on a
collapsed head opens that one with the caret in it, and a press on the open head collapses
it. It has no Send. Its button moves its whole text, the first line included, with its
anchors, attachments, tags and folds into the prompt, a file still uploading included
(KYO-920), and the scratchpad leaves. The button reads Create prompt while the prompt is
empty, and the prompt is then the scratchpad's box under its id; it reads Send to prompt
while the prompt holds words or marks, and the text is then added after the prompt's last
line as it was typed (KYO-936). A scratchpad that holds no words, blank lines being none, and
no marks leaves when the caret is put in another box of the composer or in the reminder list
(KYO-939): the removal is the one Delete makes, so it is saved with the draft and reaches
another device as a deleted box does. It stays while the caret is in it and while the focus is
outside the composer, and a mark on an empty line or a file still uploading keeps it. A removal
made while a move is drawn is part of the move and does not end the chance to undo it. One
section is moved with
Send to prompt (KYO-904), in the panel of a paragraph's gutter mark, which a right-click in the
gutter also opens, and which only a scratchpad's panel holds: the paragraph with the lines nested under it, or a heading
with what follows it up to the next heading of its level or a section break, goes to the end of the prompt,
outdented, with the anchors, attachments and tags of each line, and leaves the scratchpad;
a section that was folded arrives folded (KYO-913). What a section is and how its lines move are `sectionEnd` and `moveLines` in
`web/src/outline.ts`.

Command-Z in a box directly after one of these moves takes the move back, and
Command-Shift-Z then makes it again (KYO-936). A move draws both boxes again, so their own
undo histories begin after it; the page therefore keeps the composer as it stood before the
last move and after it, and shows the one or the other: each box's text, marks, attachments
and folds, the scratchpads' order, the open scratchpad and the caret. A file that was still
uploading is held as the same item in both, so the server's answer reaches whichever box
holds its line, and a file the server refuses leaves both. Putting the boxes back is saved
with the draft as any change is. One move is held, and only until the composer next changes
in another way: a letter typed, a mark placed or removed, a box added, deleted or dragged,
a send, or a draft from another device that changes a box. After that the key acts on the
box's own history, because putting the boxes back would discard the later change. Edit >
Undo and Edit > Redo act on the move as the keys do (KYO-915, below).

A line's marks follow it when it is cut and pasted (KYO-938). The system clipboard carries
text alone, so the editor keeps beside it the last cut of whole lines made in this window: a
selection that begins at a line's start and ends at a line's end or at the start of the next
line, with what each of those lines held. A paste of exactly that text, into the same box or
another one of the window, puts the anchors, attachments and tags on the pasted lines, in
their order, in the transaction that inserts the text, so that one Command-Z removes both; the
cut is then forgotten. A copy, a cut that begins or ends inside a line, and a paste of other
text carry nothing. A file still uploading is held as the same item, and its upload is
repointed to the box that holds the line now. The behaviour is in `web/src/editor.ts` and is
tested in `web/test/cutmarks.test.ts`.

A scratchpad is a box of
the same draft with a `scratch` object, so it is saved,
merged between devices and carried between sessions as a prompt is. Which scratchpad is open
is kept by the window, as a box's folds are, and is not saved: each device shows open the
scratchpad its own caret was last put in, and a window that has put the caret in none shows
them all collapsed. Builds before KYO-936 saved a `collapsed` flag in that object, which is
no longer read. Earlier builds kept a heading in that object, apart from the
text: a scratchpad saved with one opens with the heading as the first line of its text and its
marks one line lower, and is saved that way with its next edit, so the heading is moved once.

A draft saved before scratchpads, or a merge that kept two versions of the prompt, can hold
several boxes that are not scratchpads. The last of them that holds anything is the prompt and
the others are shown as scratchpads, which is saved with the next edit. A held prompt taken
back to edit is the prompt again, and what was typed in the prompt meanwhile becomes a
scratchpad above it.

A prompt is not posted to a session whose Claude Code is logged out, since the session would
only refuse it. The server reports that state in the session's facts as `logged_out`
([`serve-and-desktop.md`](../../docs/reference/topics/serve-and-desktop.md) says how it is
decided), and on Send the composer's note reads "This session is logged out of Claude Code, so
nothing was sent. Log in from the terminal with /login, then send again.", with a button that
opens the terminal. The prompt stays in the box, and the note goes once the facts no longer
report the state. The check is in `attemptSend` in `web/src/chat.ts` and is tested in
`web/test/composerstatus.test.ts`.

### The composer's sections

<!-- governs:
- apps/apple/web/src/chat.ts#sectionAt
- apps/apple/web/src/chat.ts#drawSections
- apps/apple/web/src/chat.ts#enterScratch
- apps/apple/web/src/chat.ts#drawPromptSummary
- apps/apple/web/src/chat.ts#dragScratch
- apps/apple/web/src/chat.ts#placeBoxes
- apps/apple/web/src/agenda.ts#agendaPeek
-->

The composer's column holds three sections, from the top: the session's task list, the
scratchpads and the prompt (KYO-925). The section in use is the one the focus last entered,
and the prompt when the page opens; it changes when the focus enters another section, and not
when the focus leaves the composer. It grows as its content needs, to all that the other two sections' summaries leave of the
column, and scrolls within itself beyond that (KYO-925, KYO-935). The scratchpads in use stop
when the task list's top reaches the pane's top, which the column has no bar above (KYO-971); the
task list and the prompt in use stop at the same place, so that the other two sections' lines
remain whole and on screen. Each other section is drawn as a summary of about one
line: the task list as the first three of the person's unchecked items, one line each, and an italic
grey line below them naming the rest by whose they are, as "2 more of yours, 4 of Claude's…"
(KYO-931); each scratchpad as its head, one under another; and the prompt
as its first line that holds words followed by an ellipsis, italic and grey, above its Delete
and Send. A press on the list's items or line, on another summary, or on a scratchpad's head while the scratchpads are drawn as heads,
goes into that section with the caret where it was; a scratchpad pressed this
way is the one opened. The text of a
section drawn as its summary stays in the page out of sight, so that anything that puts the
caret in it, such as an anchor chosen in the chat, opens the section. The column does not
scroll; the scratchpads scroll together within their own part of it.

A scratchpad is moved among the others by dragging its head, its fold toggle included
(KYO-926). The box follows the pointer, a line shows where it will land, and when the button is
let go it is put there and the draft is saved in its new order, which another device showing
the draft then takes. A press on the head that moves less than four pixels opens the
scratchpad or collapses it, as a press without a drag does.

### Anchors in an unsent prompt

<!-- governs:
- apps/apple/web/src/chat.ts#addAnchor
- apps/apple/web/src/chat.ts#attachFile
- apps/apple/web/src/chat.ts#anchorsHeld
- apps/apple/web/src/chat.ts#anchoredBlocks
- apps/apple/web/src/chat.ts#paintAnchors
- apps/apple/web/src/chat.ts#paintStalePlaces
- apps/apple/web/src/chat.ts#paintStaleAnchors
-->

Placing an anchor is a step of its own in a prompt's undo (KYO-780): Command-Z directly after
it takes the anchor back and leaves the text as it was, and Shift-Command-Z puts it back. The
marks are kept in the editor's state, and placing or removing one, an attachment or a tag
included, is a step of the same history as the edits of the text (KYO-910), so the keys and
Edit > Undo step through both in the order they were made. Typing is one step until a pause
of half a second.

Edit > Undo and Edit > Redo are sent to the page while a box's words hold the focus
(KYO-915). WebKit performs the two items from its own undo manager, which holds what was
typed in a text field and no step of an editor's history: an anchor placed in a box, or a
move between boxes, is not in it, though Command-Z, which the page reads as a key, takes
either back. The page therefore tells the app, in an `undo` message sent
whenever the answer changes, whether a box's words hold the focus and whether there is then
something to undo and to redo: a held move (KYO-936), or a step of that box's history.
While a box has the focus `ChatPage` responds to `undo:` and `redo:`, enables each item from
that message, and calls `window.kyo.undo()` or `window.kyo.redo()`, which take a held move
first and otherwise a step of the box's history, as the keys do. An enabled item takes its
key equivalent, so Command-Z then reaches the page by the same call. While no box has the
focus `ChatPage` does not respond to either action, and both go on to the window, which
performs them from WebKit's undo manager for the page's other text fields.
`Tests/KyoseiMacTests/UndoRoutingTests.swift` checks both cases against the built renderer;
it finds the responder that takes each action by walking the window's responder chain, since
a test process has no key window, and does not see the app's own Edit menu.

What an unsent prompt is anchored to is highlighted
in the chat, and in the History reader while it holds the anchor's session (KYO-972). The
highlight goes when the anchor does, unless another prompt holds an anchor on the same words. An anchor of a sent paragraph that the server reports as stale (KYO-712)
cannot be highlighted, so the chip above that paragraph in the sent prompt reads "stale reference"
and its title says that the document was edited or moved since, and names the paragraph. A
chip for an anchor to a file reads "stale reference" when the file does not hold the anchored
text and "file deleted or moved" when the file is gone, and its title quotes the first words of
what was anchored, which the server stores with the anchor (KYO-977). The line the server
types above such a paragraph reads `on file <path> line <n> was "<first words>" (no longer
there)`, or `(file deleted or moved)` when the file is not served; an anchor without stored
text reads `(words unavailable)`. The page reads each form as the same file and lines (KYO-983). One whose text the server
found at other lines is not struck, and an edit near an anchor whose own lines are unchanged does not strike it (KYO-981); its title names the new lines and a click opens the file
there. An anchor placed in the Files view sends the anchored lines and two lines either side as
the view showed them when it was placed. `fileanchors.test.ts` covers these.

The page's tests are in `web/test/` and run with `npm test` in `web/`. Those in
`anchors.test.ts` need a web view: they build the page, open it in a headless Chrome and feed
it the frames the app would send, and are skipped on a machine with no Chrome.

### Lists and headings in an unsent prompt

<!-- governs:
- apps/apple/web/src/outline.ts
-->

A prompt is sent as typed, so a nested list and a line beginning with `#` reach the agent as
markdown. The composer draws them (KYO-902): each indented line has one light vertical guide
for each level of indentation, under the marker of the item it is nested in, and a heading
line has a rule above it and a tint behind it, stronger for `#` than for `##`, and is set in
semibold. A line of three or more hyphens alone, markdown's thematic break, is drawn as a
horizontal rule across the box, with its hyphens kept faintly beneath it (KYO-923). Each is a decoration of its line in the box's editor (KYO-910): the guides are the
line's background, so they run down every row it wraps to, and the rows a long item wraps to
start under its words. None of it changes the text. Which lines are indented and which are
headings is decided in `web/src/outline.ts`.

A heading's section has a vertical line beside every row it holds, the heading's own included,
and a section nested in another has a second line beside the first (KYO-917), so that a line
after a list under a heading is seen to belong to the heading. The lines are markers of a
gutter of their own, the innermost, directly left of the text (KYO-918), so they run unbroken
down wrapped rows and lie over neither the guides nor the marks. A heading's bar reaches left
over that strip to the line of its own section, a `#` bar to the first line and a deeper
heading's to the second, so each line runs down from the end of its bar; a line before the
first heading has none. A section break ends every section above it (KYO-923): two blank
lines in a row, or a line of three or more hyphens. The section lines stop above the break,
and the lines after it, up to the next heading, belong to no section. A single blank line
does not end a section. The break is the composer's rule rather than markdown's, in which a
heading's section runs to the next heading, and it changes nothing in the text that is sent. Which
lines a section holds is `headingSections` in `web/src/outline.ts`, from the same
`sectionEnd` that folding and Send to prompt use.

A heading's section and a list item's nested lines fold (KYO-913). The section is the one Send
to prompt moves: a heading's runs to the next heading of its level or above, and an item's
holds the lines nested under it, and neither runs past a section break. A chevron in a narrow gutter between the marks and the text
(KYO-917) folds the line under the pointer and stays on a folded line to unfold it; Command-Option-[ and
Command-Option-] fold and unfold the caret's line. A folded section is drawn as a placeholder
after its first line, which names how many of the hidden lines hold a mark, since their marks
are not drawn. Folding changes nothing that is saved or sent. The window keeps each box's
folds while the app runs, also when the box is drawn again after a merge, a move to the prompt or its undo,
and they are not saved in the draft. The arrow that marks where the next anchor lands is
drawn in the same gutter, beside the paragraph's mark. The section lines, the marks, the
chevron and a line's first character stand at least four pixels apart, and the text starts
52 pixels from the box's edge; the widths are `TEXT_START` and the constants before it in
`web/src/editor.ts`.

### A session's task list

<!-- governs:
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#showAgenda
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#agendaFrame
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#loadAgenda
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#agendaChanged
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#saveAgenda
- apps/apple/web/src/agenda.ts
- apps/apple/web/src/chat.ts#agendaFrame
- apps/apple/web/src/chat.ts#agendaItemsNow
- apps/apple/web/src/chat.ts#saveAgenda
- apps/apple/web/src/chat.ts#agendaRow
- apps/apple/web/src/chat.ts#drawAgenda
- apps/apple/web/src/chat.ts#agendaAnchorChip
- apps/apple/web/src/chat.ts#agendaAnchorButton
- apps/apple/web/src/chat.ts#agendaAnchorEntries
- apps/apple/web/src/chat.ts#openItemAnchor
-->

A live session's task list (KYO-770, KYO-771) is drawn above the composer's prompts, in a
slightly dimmed bubble that is the first of the composer's sections; while another section is
in use it is drawn as its first three unchecked items of the person's and a line counting the
rest (KYO-925, KYO-931); the drawn items take no check or edit until the list is open. The person
adds items and edits, checks and removes their own; the orchestrator's items show their state
and take no press, since the server refuses a device's change to one. The app reads the list
when it turns to a live session and again when the session's stream says its etag changed,
and a save the server refuses as stale leaves the typed words in their field and says so. A
token that may not read the list is told why in the bubble.

With no live session the bubble shows the project's list (KYO-901), which the server answers
with the list of the project's most recent session. The person reads and changes their items
there on any device, and the next session's first brief carries what is unchecked into its
own list. The project's event stream says when a list was saved, and the app then reads the
project's list again, so an item added on one device appears on the other. A project that has
had no session has no bubble.

An item of the person's can be anchored to one place to return to (KYO-996): words of a prompt
or reply in the chat or in the History reader, a record or a part of one, or lines of a file
in the Files view. The right-click menu that anchors a prompt's paragraph lists the person's
unchecked items under "Anchor a reminder", and the anchor button beside an item starts anchor
mode for that item, in which the next press on such a place anchors it; anchoring an item again
replaces its anchor. The anchor is drawn after the item's words as a chip, which opens the place
as a prompt's anchor chip does: in the chat when the place is in the session followed, and
otherwise in the History reader. An item carried into a later session's list keeps its anchor,
which then opens in the reader. The chip's × removes the anchor. The server keeps an item's
anchor through an edit, a check, and a save from a device that sends the item without one, and
`kyo agenda` and the prompt hook print what an item is anchored to at the end of its line. The
anchor is stored in the shape the draft gives a paragraph's anchor, less the file lines a sent
anchor carries, as `src/kyosei/cmd_agenda.py` states.

The app's part is `showAgenda` and `saveAgenda` in `SessionFeed.swift`; the page's is
`web/src/agenda.ts` and the section of `web/src/chat.ts` that draws it.

### Spelling in the page's text fields

<!-- governs:
- apps/apple/Sources/KyoseiMac/ChatView.swift
-->

The page's text fields underline misspelled words and change nothing that is typed (KYO-796).
WebKit on macOS takes both from the app's defaults rather than from the page: it underlines
when `WebContinuousSpellCheckingEnabled` is true, and it applies the system checker's
corrections, which include the capital at the start of a sentence, when words are being
underlined and `WebAutomaticSpellingCorrectionEnabled` is true or absent with the correction
on system-wide. `ChatPage` in `ChatView.swift` registers the first as true and the second as
false before the web view is built. The Edit menu's Check Spelling While Typing stores a
choice of the underline under the first key, and a stored value is read before a registered
one, so a choice made there is kept. The menu has no Correct Spelling Automatically item,
since the correction is off by design. Smart quotes, smart dashes and text replacement have their own keys and still follow
the system-wide settings. A box of the composer is an editor whose text is in a
`contenteditable` element marked `spellcheck="true"` (KYO-910), so WebKit checks it as it
checked the text area, and the page does not cancel a right-click on its words, so the menu
keeps the checker's suggestions. `Tests/KyoseiMacTests` builds the web view without a
window and checks the keys and that text typed into such an element is left as typed.

A file dragged onto a box from the Finder is handled in two parts. The page attaches an image
or a PDF to the paragraph it fell on. The editor inserts no other file's contents, and WebKit
inserts no path into it, so `ChatPage.performDragOperation` reads the paths of the other
files from the drag and hands them to the page with the point of the drop
(`window.kyo.dropPaths`), which inserts them, one to a line, where they fell.

The menu on a box's words is rebuilt from WebKit's (KYO-912, KYO-918): a misspelled word's
suggestions with Ignore and Learn, then Bold, Italic and Regular (KYO-975), then Indent and
Outdent, then Cut, Copy and Paste. WebKit's
other items, which suit a web page more than a prompt, are left out there. The suggestions
are taken by their place, as the groups before the first one that holds Look Up, Cut or a
submenu, because WebKit's names for its items are not documented; if Cut, Copy and Paste are
not found, nothing is left out and the items follow the suggestions. Of the two spelling
settings that WebKit's submenu held, Check Spelling While Typing is in the Edit menu's
Spelling and Grammar (`SpellingCommands` in `App.swift`): the item sends the web view WebKit's
own action and shows the stored setting as its tick. Correct Spelling Automatically is not
offered, since the page corrects nothing. On every right-click the page posts a
`composerMenu` message saying whether it was on a box's words, before WebKit's menu opens, and
`ChatPage.willOpenMenu` adds the items when it was. Indent and Outdent call `window.kyo.indent`
and `window.kyo.outdent`, which act on the focused box's selection as Tab and Shift-Tab do and do
nothing when no box has the focus. Bold, Italic and Regular call `window.kyo.bold`,
`window.kyo.italic` and `window.kyo.regular`, which act as Command-B and Command-I and the
removal of markers described below.

Emphasis is drawn in a box over its text, which is never changed by the drawing (KYO-975).
`liveEmphasis` in `web/src/editor.ts` reads each visible line with `emphasisRuns`, the same
reading `emphasis` gives a sent prompt, and marks the runs of `*italic*`, `**bold**` and
`` `code` ``. A run's markers are hidden while no end of the selection is inside the run or at
one of its markers, and are shown otherwise, so that they can be edited or deleted; a box that
does not hold the focus hides them all. The text sent, the draft and scratchpad saved, a copy and
the marks on lines are the text as typed. Command-B and Command-I wrap each non-blank stretch of
the selection in `**` or `*`, with the stretch's outer spaces left outside, and remove the markers
when every stretch is already such a run or the body of one; with no selection they act on the
word at the caret and do nothing where there is none. Regular removes the markers of every
italic and bold run that the selection overlaps, or that holds the caret, and leaves code as
typed. The menu offers the three items on every right-click on a box's words, with or without a
selection.

Below a menu's last item macOS draws rows of its own: AutoFill, the Continuity items and
Services, as observed on macOS 27. They are items of menus the system keeps and are not
among the menu's `items`, so they cannot be removed from it, and they are attached before
`willOpenMenu` runs. `ChatPage.systemItems` finds them as the items the menu's
`accessibilityChildren` lists and its `items` does not, and on a box's words they are hidden.
The system attaches them again, shown, to the next menu, so other menus keep them.

`web/test/composermenu.test.ts` checks the page's part in headless Chrome.
`Tests/KyoseiMacTests/MenuTrimTests.swift` opens the menu itself: it puts the web view in a
window, sends a right mouse press to a misspelled word in an editable element, reads the
titles drawn in the menu's window and cancels the menu. It runs only in a login session that
has the screen, where it shows a menu for about a quarter of a second, twice.

## Views

<!-- governs:
- apps/apple/web/static/chat.html
- apps/apple/web/src/chat.ts#VIEWS
- apps/apple/web/src/chat.ts#currentView
- apps/apple/web/src/chat.ts#drawViews
- apps/apple/web/src/chat.ts#showView
-->

After the dropdown and the links, the bar lists the views, and choosing one replaces the pane
under it. The
chat stays drawn beneath the others and keeps following its session, so returning to it
reloads nothing. A view is one entry in `VIEWS` in `web/src/chat.ts` and the elements of
`web/static/chat.html` marked with its `data-view`.

The project's name in the views bar is amber, in every view, while the followed session
waits on the person and no subagent, background shell or monitor runs (KYO-922, KYO-970, KYO-984); the Chat item
no longer changes colour. A project in the bar's list of the other projects' sessions is amber
when its own live session waits: the server's session list states each row's `screen_state` and
`background`, `SessionRow.waiting` in `ServeClient.swift` reads them as the page does, and the
projects frame carries the result as `waiting`. The page counts the
session as waiting when it is live, its pane has been read, and either nothing runs or the
terminal shows a question or a permission prompt. The same wait makes the line under the
composer red and has the app keep its Dock icon bouncing while another app is in front, until
the app comes to the front or the session works again (`DockAttention` in `ChatView.swift`).
A question asked with `AskUserQuestion` is drawn in the chat from the call's input, with a
button that opens the terminal, where it is answered. Claude Code writes the call to the
transcript only when it resolves, so while the question is open the page draws it from the
`pending_tool_calls` of the session's stream, which `kyo serve` fills from the session's
`PreToolUse` hook (KYO-940). The transcript's record of the call has the same id and is drawn
in the same card, which then says whether the question was answered. Until the screen is
read as showing the question, the card alone makes the line under the composer say that the
session waits for an answer, and the line follows the screen again once the call is answered or
withdrawn (KYO-1013). The answer is a turn of
the person's: an option picked from the question is drawn as a chip with a tick under the
question's words, and text typed in place of an option is marked `typed`, so that neither
reads as a prompt the person wrote.
A file an agent sends the person with `SendUserFile` is drawn the same way, as a card at its
place in the turn and outside the run of tool calls, with the call's caption (KYO-993). The
call names each file by its path on the server's machine; `kyo serve` places it in a root the
file routes serve, under `sent_files`, and the page asks the app for it by that root and path
(`files` with `want: "sent"`, answered as `filesSent`), so a window on another machine shows it
too. An image is drawn as the image and any other file as a link by its name, which opens it in
Files; a file in another session's scratchpad says that Files shows the followed session's. A
file the server does not serve is named, with a sentence saying it is on the server's machine
and not served, and a file that is not there says so. The History reader draws an ended
session's cards among its prompts and replies.

### Search in a view

<!-- governs:
- apps/apple/web/src/search.ts
- apps/apple/web/src/chat.ts#searchable
- apps/apple/web/src/chat.ts#indexed
- apps/apple/web/src/chat.ts#runSearch
- apps/apple/web/src/chat.ts#hitsOnScreen
- apps/apple/web/src/chat.ts#paintHits
- apps/apple/web/src/chat.ts#refreshSearch
- apps/apple/web/src/chat.ts#moveToHit
- apps/apple/web/src/chat.ts#openSearch
- apps/apple/web/src/chat.ts#closeSearch
-->

Command-F searches what the view shows: the chat, the open record or the open file (KYO-741,
KYO-754). The query is matched as one phrase, without regard to case, against the text as it
is drawn, and nothing in it is an operator. A record's unopened folds are searched too, and
stepping to a hit inside one opens it. Every hit is counted, but only the hits on screen are
marked, and none inside a shut fold: the web view was measured stalling for about a
millisecond for each marked range that lies in a shut fold. The matching is in
`web/src/search.ts`.

The search control is one bordered box of a fixed width, as a browser's find bar is, with the
close button outside it at the right (KYO-924). The field fills the box; the count and the
previous and next buttons stand inside it at its right and are drawn only while the field holds
words, so the box keeps its place and width empty, with words, and whatever the count says. It
is one element, and is the same in the chat, a record, a file and History. A press on an arrow
leaves the focus in the field, and Return, Shift-Return and Escape act as before.

### Records

<!-- governs:
- apps/apple/web/src/records.ts
- apps/apple/web/src/chat.ts#drawKindControls
- apps/apple/web/src/chat.ts#drawRecordLists
- apps/apple/web/src/chat.ts#recordItem
- apps/apple/web/src/chat.ts#drawRecord
- apps/apple/web/src/chat.ts#enterRecords
- apps/apple/web/src/chat.ts#openRecord
- apps/apple/web/src/chat.ts#closeRecord
- apps/apple/web/src/chat.ts#recordFrames
-->

Records shows the project's records, one at a time. With none open it shows a home laid out
as the Files home is (KYO-862): a fixed column beside a table. The column lists six
Locations, each a filter of the table and each with its count: Awaiting you, Dispatchable,
Other open, Closed, Reference and All. Reference holds the decisions, discussions and
evidence, which stand as knowledge and are never work to finish, so Closed is finished work. Below them are Plans, the open plans, each a filter of the table
to the records that belong to it (the list's `plan` field, KYO-864), then Recents, the
records viewed last, and Mentioned, the records the chat names. The table's columns are Name, Kind, Status and Modified; a
press on a column's head sorts by it and a second press reverses it. Name sorts by the
record's number, which is the order of creation. A search field above the table, with a
Kind control of its own, narrows the chosen Location's rows. A record is placed and shown by
its standing, so a current decision is in Reference and not among the open work.

Either search field finds a record by the words of its id and title, which the list's rows
hold, and by the words of its open gates, its criteria and its description, which they do
not (KYO-933). The first is matched in the page as each letter is typed. For the second the
page asks the server once the typing has stopped, with `cmd/list?search=` (`kyo list
--search`), and adds the records in the answer to those already shown; the filters and the
chosen Location apply to both. A record found by a word that its id and title lack carries a
line under its title that names where the word was found, as `Gate g2`, `Criterion c3` or
`Description`, with an excerpt of that text in which the words are marked. The answers are
dropped when the lists are read again, and the rows last found stay until the new answer
comes. The text is not sent with the list because the list is read again at every change to
the store: measured on this project's store of 933 records, the list is 342 kB and would be
2.5 MB with the text, and a search is answered in about 75 ms.

Two further Locations hold what is in the store and is no record (KYO-869): Shift notes, every
note of the shift log, and Briefs, every brief the store kept. Each lists newest first, and
one opens as a page in the Records view: a note with its author, its time and its text, and
a brief with the shift notes and the ledger's events since the brief before it. A note that
was the last written before a session began stands as `handoff`. The page of either names
its session as a link that opens the session in History; a note carries no session, so its
session is the one whose opening brief came last before it. The note written last has a row
of its own in the side column. These read `cmd/shift-notes`, `cmd/briefs` and
`cmd/briefs/<id>`.

The drawer is away on the home, where the fixed column stands in its place, and is back
beside an open record. It holds three lists, Awaiting you, Recents and All, which share its
height and scroll separately, and its search
field, its Open only filter and its Kind control (KYO-785) narrow all three. The Kind
control is a dropdown of the kinds the store holds, with a checkbox each. A `kind:plan` or
`kind:plan,task` token typed in either search field names the same kinds, and the rest of the
query is searched as text. While a kind is checked the control
names it in the accent colour, with an x that clears it. A
`kyosei://` link in the chat opens its record there. The view reads `cmd/list`, `cmd/next`,
`cmd/gates` and `cmd/show/<id>`, which need no device token, and reads them again when the
project's event stream reports a change to the store. Its logic is in `web/src/records.ts`.
Evidence that names a composer attachment (`kyo attach` given an image) is drawn as the image
where the evidence is listed, fetched through the attachment route with a device token, as a
prompt's attachment is; a PDF is named in a chip, and a file the server no longer has is
named in words.
The viewing history is kept in the app's own defaults for each server and project, not in
the store.

### Files

<!-- governs:
- apps/apple/web/src/files.ts
- apps/apple/web/src/chat.ts#linkPaths
- apps/apple/web/src/chat.ts#askPath
- apps/apple/web/src/chat.ts#dressPathLink
- apps/apple/web/src/chat.ts#drawFilesSide
- apps/apple/web/src/chat.ts#fileMarkdown
- apps/apple/web/src/chat.ts#fileSource
- apps/apple/web/src/chat.ts#drawFile
- apps/apple/web/src/chat.ts#showFile
- apps/apple/web/src/chat.ts#refreshOpenFile
- apps/apple/web/src/chat.ts#refreshTree
- apps/apple/web/src/chat.ts#enterFiles
- apps/apple/web/src/chat.ts#fileFrames
-->

Files shows the project's files as `kyo serve` serves them: the code repository and the store
repository, each as git shows it, and the followed session's scratchpad directory when the
server has one for it. The side bar holds a chip for each of these roots, the chosen root's
tree, a toggle for dotfiles, which are hidden at first, and the files the session's replies and
prompts have named, newest first. A markdown file is
drawn as a reply is, and its relative links and images are read against its own folder. A source
or text file is read-only, with line numbers and with colouring for the types the renderer
knows. An image is shown, and any other file is described by its name, type and size. A text
file longer than 400,000 characters is shown as its first lines, with the rest offered, and the
whole of one longer than 1,500,000 characters is drawn without colouring. While the view is
shown, the open file is asked for again every three seconds with its `ETag`, which the server
answers without the bytes when nothing changed, and the open folders every twelve.

A file path in a reply, a prompt or a record's page is drawn as a link when the server's
`files/resolve` route places it in a served root, and a click opens it in Files, at the line
when one follows the path after a colon. The words asked about are absolute paths, paths under
`~/`, and relative paths that hold a slash and an extension; fenced code blocks are left as
they are. The logic is in `web/src/files.ts`. All of this needs the device token to hold the
`files` permission. Without it the view shows the server's refusal and no path is a link.

A path under the scratchpad directory a session recorded is asked about with that session, which
is the followed one in the chat and the one being read in History, so that the server places it
in that session's Scratch root and a client on another machine reads it through the server. In
the chat the link opens in Files; in History, where the session read is usually not the followed
one, it offers the path to copy, since the Files view shows the followed session's scratchpad.

In the Files view the page shows its own menu on a right-click and never WebKit's, except in the
search field (KYO-973). A row of the tree or of a list, and a location, offers Copy path and
Reveal in Finder for the path it stands for; the open file's page offers Anchor with Reveal in
Finder below it where the click is on a block or a selection, and the path's menu elsewhere. The
Finder item is the one `showPathMenu` adds when the app says the path exists on this machine, and
a path the server states no absolute place for, as a per-session root's files, gets none.
In the Records view a right-click on a record's row, or on a part of the open record's page that
is not a citable element, offers Anchor to the whole record, worded by its id and the first words
of its title; a citable element is anchored as before, and nothing else shows a menu.

### History

<!-- governs:
- apps/apple/web/src/searchhistory.ts
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#history
- apps/apple/web/src/chat.ts#enterHistory
- apps/apple/web/src/chat.ts#askHistory
- apps/apple/web/src/chat.ts#drawHistory
- apps/apple/web/src/chat.ts#drawHistorySessions
- apps/apple/web/src/chat.ts#drawOpened
- apps/apple/web/src/chat.ts#openMessage
- apps/apple/web/src/chat.ts#showReaderPlace
- apps/apple/web/src/chat.ts#drawReader
- apps/apple/web/src/chat.ts#historyFrames
-->

History searches what was said in the project's sessions (KYO-825). It has a search field and
two chips, You and Claude, which choose whose messages are searched. A query of two characters
or more is sent to the server's `search` route, and each result names who wrote the message,
when, and the session's title, above an excerpt with the match marked. A click opens that
session's chat at the message, reports the result to the server's `history/recent` route, and
leaves a Results button in the top bar that returns to the list. The side bar lists the
results opened most recently as the server keeps them, so that every device shows the same
list. The side bar also lists the project's sessions, newest first, and the landing page
below the search field lists the same rows (KYO-995), so a project opened with the drawer
shut shows its sessions; while the drawer is docked open the landing page does not repeat
them, a search puts the list away until the field is cleared, and a project with no
session says so. Command-Shift-F opens the view. It needs a device token of any permission and a project
that has opted in to reading transcripts. The logic is in `web/src/searchhistory.ts`, and the
view itself is drawn in `web/src/chat.ts`. The reader draws a session's prompts and replies,
and the cards of the files its agent sent with `SendUserFile` among them by time (KYO-993).

A prompt or reply in the reader is anchored as one in the chat is (KYO-972): a right-click
offers Anchor and Copy, and anchor mode takes a press on it. The anchor names the session the
reader holds, so a prompt written in a new session can refer to a passage of an earlier one.
The server sends it as the line for another session's turn, `on your reply <uuid> in session
<id> "..."`, and the receiving session finds the passage with `kyo transcripts search` on the
quoted words. The composer's chip for such an anchor opens History at the passage.


### Config

<!-- governs:
- apps/apple/web/src/config.ts
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#config
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#showConfig
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#configWrite
- apps/apple/web/src/chat.ts#askSession
- apps/apple/web/src/chat.ts#configControl
- apps/apple/web/src/chat.ts#enterConfig
- apps/apple/web/src/chat.ts#drawConfig
- apps/apple/web/src/chat.ts#configFrames
-->

Config (KYO-953, KYO-959; proposal KYO-950) shows a project's configuration and the
machine's, and changes the settings that the document marks editable. It is the last item of the views bar, and also opens from the app
menu's Config… item (Option-Command-comma) and from a button in the Settings window, which
send the page an `openView` frame. The page asks the app for two documents, which the app reads
with the device token and hands back with each one's status: `GET /v1/projects/{project}/config`
and `GET /v1/settings`, served by the routes of KYO-952. The side column lists sections and the
page shows one. The page holds the order and titles of the sections (`PROJECT_SECTIONS`,
`MACHINE_SECTIONS` in `web/src/config.ts`) and no list of setting keys: every row is drawn from
an entry of the document, so a key a later build adds appears as a row, in a section titled by
its id when the page does not know it. Decisions of the setup guide that hold no key are rows of
the Setup decisions section, and omitted ones are not drawn.

A row shows the setting's name, its decision id, its value, or "not set" with the document's
`absent_means`, its onboard status as a chip, the reason for its class, and the comment above
the key, verbatim: collapsed to its first line, and open to the whole text. A record id in a
comment is a link that opens the record in Records. The class is told by the bar at the row's
left and a badge: shown only (grey), editable (green) or request (amber); a shown row the
document marks `request_also` says so in its badge.

An editable row carries the control its `write` descriptor describes, chosen from the shape of
the value the descriptor names and never from the setting's name: a text field with Save and
Clear (`worker_model`), a number field with Clear (the timeout ceiling, sent as a whole number
when it is one and otherwise as typed, for the server to refuse), a segmented choice
(`docs_coverage.level`, the prior-art state), a switch (`serve_idle_message`), a model field and
a menu for the effort of an agent type, and Turn off where only `false` is accepted
(`read_transcripts`). A control writes by the route the descriptor names, as a POST through the
app (`configWrite`) with the etag of the file the document was read from as `If-Match`. A write
that succeeds is followed by a read, which shows the new value and the row's latest change from
the document (`last_change`). A setting whose `write.one_way` is set shows that sentence, and
asks for confirmation before the write is sent.

A refused write leaves the control at the server's value and prints the refusal's sentence under
it. A 412 also reads the document again and says what the value now is, and keeps the attempted
value in the field. An answer that is not a refusal (no answer, a 5xx) is printed as a failure,
and the row is not known to be written until the next read. Every control is disabled, with its
reason printed under it, when the device lacks the `config` permission (naming `kyo devices grant
<device> --permission config`), when the server is stale, and when the file is one the build
cannot read.

A request row whose document entry carries `request.header` has Ask the session…. It places the
header and an empty line in the composer of the session the window follows: in the prompt box
when that is empty, and otherwise in a new scratchpad. With no session live it is in the
project's draft, which the next session takes, and the row says so. The control sends nothing.
While a box whose first line is the header exists, the row reads In the composer, and no other
mark; deleting the box clears it. The page does not compose a header, and a setting the document
gives none (`serve_send`, `orchestrator_command`) has no request control. `read_transcripts`
carries a write descriptor and no request header, so it has Turn off and no request control.

The view reads again on a `config` change event of the project's stream and when the window
turns to another project. Without a token (401) it prints the server's refusal and how a token
is issued; against a server older than the routes (404) it says so and names the server's build
from `/v1/version`; a `config.yml` the build refuses (`readable: false`) is shown with the
refusal and the values of the raw file. The logic is in `web/src/config.ts`, tested in
`web/test/config.test.ts`, and the scenarios of the check build drive the view against a real
server: H reads (`check/test_scenario_h.py`), I writes, refuses and meets a 412
(`check/test_scenario_i.py`) and J places requests (`check/test_scenario_j.py`), with the check
build's device given the `config` permission in the run's own `KYOSEI_HOME`. The maintainer
changed a setting and placed a request from a signed build on 2026-11-16 and found both as
described (KYO-959).

### Files outside the served roots

<!-- governs:
- apps/apple/web/src/files.ts#localPath
- apps/apple/Sources/KyoseiMac/SessionFeed.swift#files
-->

`kyo serve` serves no file outside those roots, so a path that lies elsewhere on the server's
machine cannot be opened in Files. Such a path is drawn as a dotted link when it reads as a
file: it is under `~/` or one of the usual top folders, or it has an extension. A click offers
Copy path, and Reveal in Finder when the file exists on the machine the app runs on. That is
the case in two situations:

- The app runs on the server's own machine, which it takes to be so when the server's address
  is loopback.
- Settings holds a path mapping, a prefix of a path on the server's machine and the folder it
  stands for on this one, and the mapped path exists. Mounting the server's home folder over
  the network and mapping it, for example `/Users/name` to `/Volumes/name`, is one way to
  arrange this.

A file an agent sends with `SendUserFile` that lies outside the served roots is named in its
card with the same menu, and is not fetched (KYO-993). Anything else, such as opening these
files in the app itself or fetching them by another route, is left to whoever needs it. The mapping is in `localPath` in `web/src/files.ts`, and
the check and the reveal are in `SessionFeed.files(body:)`.

## Running it

<!-- governs:
- apps/apple/package.sh
- apps/apple/Sources/KyoseiMac/SettingsView.swift
-->

```
cd web && npm ci && npm run build && cd ..
swift run KyoseiMac
```

The app reads `kyo serve` at `http://127.0.0.1:47370` unless its Settings name another server,
which `KYOSEI_SERVE_URL` overrides. The project is chosen in the window, and `KYOSEI_PROJECT`
names the one a launch opens on. Reading a session needs a device
token from `kyo devices issue`, entered in Settings and kept in the Keychain; a token of any
permission reads, and the app sends it on every session read. With no token, or one the
server refuses, the chat says that a token is needed and how to issue one. Sending needs the
token to hold the `send` permission. A project with
no live session is shown a Start orchestrator button, which needs the token to hold the `start`
permission. The chat then draws no turn of an ended session, which History reads, and the
button stands under the words 'This project has no live session.' near the centre of the view
(KYO-969); the turns received are kept out of the page and drawn again if the session runs. The terminal drawer is a terminal on the session's pane, and needs the token to hold
the `terminal` permission; without it the drawer shows the pane's text and the server's reason. While it is open the
terminal covers the chat pane (KYO-753), which keeps its scroll place beneath. With no live
session the drawer shows the project's orchestrator session, found by its tmux name
(KYO-964): a session that Claude Code holds on its question whether to trust the folder has
run no hook, so the server lists no session for it, and the question is answered there. When
a start answers that the session waits on that question, the Start panel offers Open the
terminal. When a start answers that the project's session hooks are not installed (KYO-988),
the session will never be listed, so the panel says so, names the remedy (`kyo onboard` in the
session's terminal, then a new session or `/reload-plugins` there) and offers Open the
terminal; the app stops waiting for the session and gives the button back once the server's
`GET orchestrator` says the session has ended. Once Claude Code has begun, the chat follows the session and the drawer turns to its
pane. The chat follows the session in the pane when its id changes (`/clear`, `/resume`), and
while the session it shows is not live it asks for the project's sessions every three seconds
and follows one that starts later, however it was started (KYO-966). When the session it
followed has ended by the time the project is next read, as when its streams were away while the
session ended and another started, it shows the project's live session at once; a session a
person chose from History stays shown while another is live (KYO-991).
Files and file links need it to hold the `files` permission. Config reads with a token of any
permission, and its controls need the token to hold the `config` permission.

`package.sh` builds `Kyosei.app` under `.build/package`. It signs with `KYOSEI_SIGN_IDENTITY`,
and notarizes with `KYOSEI_NOTARY_KEY`, `KYOSEI_NOTARY_KEY_ID` and `KYOSEI_NOTARY_ISSUER`.
`package.sh check` builds the check build instead, which is described under "The check build
and its harness" below.

The package's icon is `Packaging/Kyosei.icns`: the characters 共生 in a brush hand with a red
seal mark, on white. It is drawn by `Packaging/icon/render.html`, a canvas page that measures
each character's ink, centres the two as a column and places the mark beside the second;
`Packaging/icon/Kyosei-1024.png` is its output, from which the sizes in the `.icns` file are
scaled. The typeface is Zhi Mang Xing, published under the SIL Open Font License, which the
page loads from Google Fonts; nothing of the typeface is kept in this repository.

With `KYOSEI_PROVISIONING_PROFILE`, the path of a Developer ID provisioning profile issued for
the app's identifier, and `KYOSEI_TEAM_ID`, the script embeds the profile and signs with three
entitlements: the application identifier, the team identifier and a keychain access group of
the same name. They let the app's executable keep the seal key as a synchronizable keychain
item, which iCloud Keychain carries (KYO-789). The executable does that only when it is run as
`Kyosei seal-key read`, `add` or `delete`: it makes one keychain call and exits before any
window is made. `kyo` is to run it that way when a person chooses the `icloud-keychain` key
store; that part of `kyo` is planned and not built. Without the two variables the package
carries no entitlement.

### The connection and its log

<!-- governs:
- apps/apple/Sources/KyoseiClient/ConnectionLog.swift
- apps/apple/Sources/KyoseiMac/SystemWatch.swift
-->

While the chat does not follow its session, the status bar says "Not live since" the moment
it stopped, and hovering says why; the app is connecting again meanwhile (KYO-725).

Every request of a server is sent on a URL session of the app's own (`Connections` in
`ServeClient.swift`, KYO-989). A URL session keeps a connection open for the requests that
follow, and to a server behind an HTTP/2 proxy, as Tailscale Serve is, it sends every request
and stream on one connection. A connection that goes silent without closing, as one can across
a sleep, is kept: each later request times out on it, and a new connection is not opened until
a new session is made. The app therefore makes a new session when a request or stream times
out, when the machine wakes, and when a network path is satisfied again after one that was
not; on a wake and on a returning path it also starts every read and stream again at once,
rather than waiting on timers the sleep may have stopped. The chat is then read again from the
top; the composer's boxes are left as they are. `kyo serve` reached on its own port closes each
connection after its answer, and is not affected by a kept connection.

The app writes a connection log to `~/Library/Logs/Kyosei/connection.log`, or to the file
`KYOSEI_CONNECTION_LOG` names, which a person can hand over after the chat stopped following
its session. It holds the app's launch with its server and project, the machine's sleep and
wake, each change of network path with whether it is satisfied and its interfaces, each read or
stream that failed with its error and the wait before the next attempt, each new session of
connections with its reason, and each return to live. Each line begins with its time in ISO 8601
with the local offset. The file is kept across launches; when it would pass 512 KiB it is moved
to `connection.log.1`, replacing the one there, and a new one is begun. A check build writes a
log only where `KYOSEI_CONNECTION_LOG` names one.

The tests are `Tests/KyoseiMacTests/SilentConnectionTests.swift`, which drive the requests
against a stand-in server whose connections go silent (`Tests/KyoseiMacTests/Fixtures/silent-relay.mjs`,
run by Node and skipped without it), and `Tests/KyoseiMacTests/WakeTests.swift`, which drive the
feed through a wake and exist only in a check build:

```
swift test --scratch-path .build/check -Xswiftc -DKYOSEI_CHECK --filter WakeTests
```

### Sampling the app during a stall

`scripts/sample-app.sh` samples the running Kyosei process and its web content processes for
five seconds each with the system's `sample` tool, all at once, and writes one file per process
to `~/kyosei/samples/`, named with the date, time, role and pid
(`20261203-111711-app-24147.txt`). Run it while the app is sluggish, for example when a click
on the scratchpad is not answered after switching to the window, and give the orchestrator the
folder: the app file shows what holds the main thread, and the web content file shows whether
the page's script is running. WebKit starts web content processes through launchd, so they are
not children of the app; the script takes the WebContent processes that started no earlier than
the app, which may include one of another application opened after it. An optional argument
sets the number of seconds.

## The check build and its harness

<!-- governs:
- apps/apple/Sources/KyoseiMac/CheckChannel.swift
- apps/apple/check/harness.py
-->

Checks that need the running app, a window and a server were made by hand. The harness in
`check/` makes them by program (KYO-944): it starts the real `kyo serve` over a temporary
store, starts a check build of the app against it, and drives and reads the app. It runs on a
Mac, in the login session that has the screen, with `make app-check` from the repository's
root. It is outside `tests/`, so neither `make test` nor CI runs it.

**The check build.** `package.sh check` writes `KyoseiCheck.app` under `.build/package-check`,
with the bundle identifier `dev.kyosei.apple.check`. It is built with the compilation condition
`KYOSEI_CHECK`, for this machine's architecture, in a build directory of its own, `.build/check`,
and leaves `.build/package` as it was. It is signed ad hoc, or with `KYOSEI_SIGN_IDENTITY`, and
the script stops if a notarization variable or the provisioning profile is set. It differs from
the app as follows:

- It holds the check channel, `Sources/KyoseiMac/CheckChannel.swift`, whose whole content is
  inside `#if KYOSEI_CHECK`. The app's build does not pass the condition, so the app's
  executable holds none of the channel. `Tests/KyoseiMacTests/CheckBuildTests.swift` reads a
  build made without the condition and fails if the name `KYOSEI_CHECK_SOCKET` is in it, and
  the app's packaging stops if the executable it built holds that name.
- It reads its server from `KYOSEI_SERVE_URL` alone and exits with status 64 when that names
  none. It has no saved server and no default one, so it cannot reach a person's own server.
- It reads its device token from `KYOSEI_CHECK_TOKEN` and never runs `security`; saving a
  token from Settings is refused, and it has no `seal-key` command.
- Its settings are its own identifier's, and it refuses to start under the app's identifier.
- It starts as an accessory app (KYO-945): its bundle sets `LSUIElement` and its delegate the
  accessory activation policy, so it has no Dock icon and starting it brings nothing in front
  of the app a person is using. With `KYOSEI_CHECK_ACTIVATE` set to `1` it is a regular app
  and asks to come to the front. It takes its window's frame from `KYOSEI_CHECK_FRAME`, as
  `x,y,width,height`.
- Its general pasteboard is one of its own (KYO-947). A cut, a copy and a paste in the page go
  through the general pasteboard, which holds what the person at the machine last copied. From
  before the app exists, every request the process makes for that pasteboard, by
  `NSPasteboard.general` or by name, which is how WebKit was measured to ask, is answered with
  a pasteboard named for the process. The one thing read of the general pasteboard is its
  change count.

**The channel.** While `KYOSEI_CHECK_SOCKET` names a path, the check build listens there on a
Unix socket with mode 0600 and answers one line of JSON for each line it is sent. A request is
`{"op": ...}` with an optional `id`; an answer is `{"ok": true, "value": ...}` or
`{"ok": false, "error": ...}`. The app acts on itself, so the channel needs no permission from
the system.

| Request | What the app does |
|---|---|
| `eval` | runs `script`, the body of an async function, in the page with `args` as its variables, and answers its value as JSON |
| `menus` | answers the main menu as a tree: titles, key equivalents, and each item's enabled state after validation |
| `menu` | validates and performs the item at `path`, such as `["Edit", "Undo"]`, as choosing it does, and answers whether it was enabled and performed, its action, and the class of the responder AppKit found for the action |
| `key` | sends one key (`key`, with `modifiers`) or types `text`, through `NSApp.sendEvent` |
| `mouse` | sends a press, a release or both at `x`, `y` in the page's coordinates; with `menu` it answers the items of the native menu the press opens, and with `choose` it chooses one. The menu is not put on the screen unless `on_screen` asks for it |
| `snapshot` | writes a PNG of the window to `path`: the title bar and status bar from `cacheDisplay`, the page from `WKWebView.takeSnapshot` |
| `state` | answers the window's title, frame and first responder, whether it is key or stands as the key window, whether the app is active and an accessory app, which app is in front, and how often the app became active and tracked a menu on the screen since the channel started |
| `window` | sets the window's `frame`, makes it key or, in an app that is not active, the window that stands as key (`key`), makes the page its first responder (`focus`), or activates the app (`activate`) |
| `pasteboard` | answers the check build's own pasteboard: its name, change count and text, whether it is what the app gets as the general pasteboard, and the general pasteboard's change count |
| `quit` | answers, then ends the app with `NSApp.terminate`, which runs the app's own quit path |

The channel does not exercise what happens before the app: the window server's delivery of
input, the menu bar's tracking, and activation. Measured on macOS 27 from a process started
in tmux: `makeKey` does not make the window key while the app is not active, and the page
then reports no focus. Keys, presses and menu items still reach the page and the menu bar,
and text typed with `key` reaches a composer box; the page takes the keys one after another,
so a scenario waits for the box to hold the text before it presses Send. Whether the app can
be activated from there was not measured.

An app with no key window finds no responder for an action sent with no target, which is how
the Edit menu's items and their key equivalents send theirs. Measured in the check build
before the request described next: Undo, Redo, Cut and Paste were disabled while a composer
box held a selection and a step to undo, the `menu` request performed nothing, and Command-X
cut nothing. A `window` request with `key` therefore makes the window the one that stands as
key (KYO-947): `NSApplication.keyWindow` and `mainWindow` answer with it where AppKit's own
answer is nil. From then on AppKit finds the action's responder in the window's responder
chain, the responder validates the item, and the action is sent, each by the code that does
so in the app a person uses. A `menu` request on Edit > Undo with a composer box in focus thus
runs the web view's own validation and its `undo:` (KYO-915), and Command-X, Command-C and
Command-V reach the Edit menu's items and WebKit's cut, copy and paste. What such a request
still leaves out of a person's click: the menu bar is not on the screen and no menu is opened
or tracked, so nothing of the pointer's path to the item, the menu's drawing or its
highlighting is run; the app is not active and the window is not key in the window server's
sense, so `isKeyWindow` is false and the page reports no focus; and the answer to "which
window is key" is given by the check build and not earned by activation. The other way, activating the app for these steps
(`KYOSEI_CHECK_ACTIVATE`, or `window` with `activate`), is not used: it takes the front from
the app a person is using, and under a locked screen it was measured to leave the app
inactive. A context menu is read without being shown
(KYO-945): a menu on the screen is tracked by the window server, which takes the keyboard and
the pointer from the app in front, so while a `mouse` request reads a menu the channel answers
`NSMenu.popUpContextMenu(_:with:for:)` itself, tells the view the menu is opening as AppKit
does, and hands the menu to the request. While another app covers the
window the page draws no frames, so its transitions do not advance; a scenario therefore
finishes the page's running transitions before it reads a place, and `snapshot` waits for a
frame for no longer than half a second. Snapshots taken of a covered window were correct.

**The harness.** `check/harness.py` holds a run's parts and says what a run is kept from. The
server's `KYOSEI_HOME`, `CLAUDE_CONFIG_DIR` and `HOME` are directories of the run. The first
`tmux` on the server's `PATH` is a wrapper that maps `-L default` and `-L kyosei`, the two
servers `kyo serve` asks for panes, to a private socket in the run's directory, refuses every
other call, and logs each call; `check/test_tmux_wrapper.py` reads that log after the server
has looked for a session's pane. The page's storage is moved into the run's directory with
`CFFIXED_USER_HOME`, and the check build's settings are deleted before and after a scenario.
A run stops only the processes it started.

**The app in front.** A run must not take the place of the app a person is using (KYO-945).
`check/frontmost.py` samples the app in front with `lsappinfo`, which needs no permission,
and judges the samples: the run fails if the check build or a test runner of `swift test` was
in front at any of them. `make app-check` starts the sampling before it builds, names each
step and each test among the samples, and fails on that judgement; the harness's last test,
`check/test_zz_frontmost.py`, fails on it too, and on a check build that says it became
active or tracked a menu on the screen. Measured with the screen locked: an app that asks to
be activated is not, and the order of apps does not move, so a run under a locked screen
passes whatever it would do to an unlocked one. The result file therefore records whether the
screen was locked, and the judgement says when its pass is not evidence. Which step of a run
took the front from an app in use, as was seen once by a person, has not been measured,
because every run since was made under a locked screen.

**The scripted session.** A scenario that uses the chat needs a live session, and a run
starts no `claude`. `check/scripted_session.py` stands in for one (KYO-946). The harness
writes it into the run's own `settings.yml` as `orchestrator_command`, with `serve_send`, so
the test server's Start route starts it in a pane of the private tmux server. It writes the
process record and the transcript a session has, runs `kyo sessions --hook` and `kyo turns
--hook` with the payloads the plugin's hooks receive, draws the screen the server's reader
classifies, reads the keys the server sends, and answers each submitted prompt with a turn of
its script. A script names events (a reply, a tool call, a question, a working row,
background work, a wait) and never transcript rows, so a scenario cannot write an order Claude
Code does not produce. The file's header states the order and timing rules, with what
measured each, and what the program does not reproduce; `check/test_scripted_session.py`
tests each rule against the server's routes, the transcript and the session's own log. The
session imitates Claude Code 2.1.319 as the recorded screens under
`tests/fixtures/session_layer/` show it, and can drift from later releases as those do.

Scenario H (`check/test_scenario_h.py`) is the Config view: sections drawn from the served document, a comment shown whole, a record id opening Records, and a refused `config.yml` shown with its refusal and read again on the config event. Scenarios I and J are the controls and the request control: a `worker_model` write with every other line of the file unchanged and a log row naming the device, a refusal under its control, a 412, and a request placed in the prompt box or in a scratchpad. Four further scenarios are built. `check/test_scenario_f.py` is Records and Files: a chosen
plan's outstanding members are red, plans are named by id and then title, the side bar has no
Latest shift note, one drawer is present in Records and in Files and docks, and an open file's
root and path are separate elements whose right-click menu offers Copy path.
`check/test_scenario_e.py` is Chat while a session works: the app's Start button starts the
scripted session, a prompt typed into the composer appears dimmed at the press and loses the
dimming when the server has typed it into the session's pane, the working line is one row
with its whole text in its tooltip, and with the chat scrolled up new replies leave the place
unchanged and are counted on the arrow. It ends with a short check that a question the
session asks reaches the chat from the session's hook while its dialog is open.

`check/test_scenario_a.py` holds two scenarios of the composer (KYO-947), with the page's
reading and driving in `check/composer.py`. Scenario A is the sequence of KYO-936, KYO-938 and
KYO-939. A scratchpad of three lines is given an anchor on a sentence of a reply, a tag and an
image, the image uploaded through the app's `attach` route to the test server, and becomes the
prompt by Create prompt. That move, and Send to prompt into a prompt that holds words, are each
made, undone and redone twice: by Edit > Undo and Edit > Redo through the `menu` request, and
by Command-Z and Command-Shift-Z through the `key` request. An assertion of a menu step holds
apart that the item was validated enabled, that the responder of its action was the app's web
view, that the action was sent, and that the page's undo was then called once, which the
runner never calls itself. A line cut from the prompt with Command-X and pasted into a new
scratchpad with Command-V carries its anchor, the cut line is found on the check build's own
pasteboard, and the general pasteboard's change count is the same before the cut and after
the paste; a Command-Z takes the paste back and another takes
the cut back, a scratchpad emptied by a cut and one added with + and left untyped leave when
the caret moves to the prompt and stay while the focus is outside the composer, and Send gives
the session's pane the anchor's line, the image's path and the text in order. After each step
the draft on the test server, which is what a second device reads and from which the marks
are read, is compared with the composer's boxes; a box with neither words nor marks has no
draft. Scenario G is the held prompt: a prompt sent during a turn is held, Edit returns it as
the prompt and what was typed since becomes a scratchpad, and the last activity reads
"1m ago" while the held prompt waits and "< 1m ago" once the turn has ended and the prompt is
delivered. The scripted turn runs 64 seconds: the last assertion needs the minute after which
the activity reads "1m ago", and nothing else in the scenario depends on the turn's length.

Some things in these scenarios are not driven as a person would drive them. Edit > Undo and
Edit > Redo are chosen through the `menu` request and Command-X and Command-V through the
`key` request, in a window that stands as key and is not key; what that leaves out is said
under the channel above. An anchor is placed through the page's context menu on a paragraph of the
reply, a tag through the panel a gutter's context menu opens, and a file by a paste event that
carries it, each as the page's own tests place them, since no `mouse` request reaches the
page's menus and panels without tracking a native menu. The scenarios of the proposal that remain
are planned and not built.

`check/test_session_start.py` and `check/test_scenario_k.py` are a new session's start
(KYO-964, KYO-965, KYO-966). The scripted session is started with Claude Code's trust question
on its screen (`--trust-prompt`, described in its header under THE START), and so records
nothing until it is answered. The first file runs against the test server alone: the
orchestrator's terminal reaches the question by the project's session name and types only
what it is sent, a first prompt of 794 characters is delivered in a pane of tmux's default
80x24, where it scrolls the input box, and `/resume` changes the id of the session in the pane
and is announced on the old session's stream. Scenario K makes the same steps in the check
build: the Start panel offers the terminal, Return typed there answers the question and the
chat follows the session, the first prompt is delivered from the composer, the chat and the
terminal follow `/resume`, and a session started through the Start route by another device,
after the followed one has ended, is followed within seconds.

`check/test_scenario_b.py` and `check/test_scenario_c.py` are the lifecycle scenarios
(KYO-948), with the project switcher's reading and driving in `check/lifecycle.py`. They start
the check build without `KYOSEI_PROJECT`, so that the project it shows is the one it saved in
its own defaults domain, which the harness sets with `harness.save_project` and clears with
`harness.forget_settings`. Scenario B serves three projects from one test server, one with the
scripted session. With no saved project the app shows the list of projects; a prompt is left
unsent in each project, and the window is switched among them with the dropdown, each time
checking the title, the chat, Records, Files and the composer against the project chosen and
that nothing of the project left is drawn. The status bar is native and is compared by the
pixels of its right-hand label in a snapshot, not read. A live-session link switches to its
project and follows its session, the prompts survive a quit and a start, and a saved project
the server no longer lists shows the list of projects. A second test, with no live session,
saves a tagged prompt to the project's draft as another device would, and checks that the app
shows it, that a session started has it once in its composer, and that a session ended with an
unsent prompt leaves it to the next. Scenario C waits until the server holds the session's
draft, which the page saves only after the app has read it, then types through the `key`
request, waits for the text to be in the box, and sends `quit` as the very next request; between
the two runs the page's own storage under the run's substitute home is removed, so that the text
restored can only have come from the server or from what the app kept in its defaults, and the
check requires that no line says it was restored, so that it came from the server. Without the
first wait the text could be typed before the app had read the draft, when a save has nowhere to
go and the quit keeps the text in the app's defaults instead (KYO-1008). A second test suspends the test
server with SIGSTOP, to the pid the harness recorded for it and resumed in a `finally`, types,
quits, and starts the app again once the server answers, expecting the text and the line that
says it was restored. A `quit` sent before the page has taken its first key leaves the
composer with the first key only; the scenarios therefore wait for the typed text.

A run writes `result.json` and `review.html` under `.build/check-run`, or under
`KYOSEI_CHECK_OUT`, and `make app-check` prints the path. The result names what was tested (the
commit, the digest of the check build's executable and the server's version), whether the
screen was locked and what the run did to the app in front, and holds each assertion with its
outcome. The review sheet shows each screenshot beside the text of what it
is a look at. The screenshots are of the check build and are taken by the app of its own
window.

The channel's requests each have a test in `Tests/KyoseiMacTests/CheckChannelTests.swift`,
which exists only in a build with the condition:

```
swift test --scratch-path .build/check -Xswiftc -DKYOSEI_CHECK --filter 'CheckChannelTests|CheckBuildTests'
```

### The harness in a macOS guest

`scripts/app-check-in-vm.sh` runs `make app-check` inside a macOS virtual machine that
[Tart](https://tart.run) runs with no window (KYO-997). The check build, the test server, the
private tmux server and the scripted session then all run in the guest's login session, so the
run puts nothing on the screen of the Mac it is started from, does not need that Mac's session to
be unlocked, and starts or stops nothing of that Mac's own `kyo serve`, tmux servers or installed
app. `make app-check` on the Mac itself is unchanged and remains the run for a Mac with no guest.

It needs Tart and, in Tart's cache, the image `ghcr.io/cirruslabs/macos-golden-gate-xcode:27.2`
(macOS 27.2 with Xcode 27.2). The script clones that image and never pulls one. Apple's licence
for macOS allows two macOS guests on a Mac; this project's guest is its own, `kyosei-app-check`,
so that other projects' guests are neither changed nor waited on beyond that limit.

```
export TART_HOME=<Tart's home>              # the cached image and the guests
export APP_CHECK_VM_WORK=<a folder>         # shared with the guest: commits sent, results
scripts/app-check-in-vm.sh setup            # once: clone the image and install what it lacks
scripts/app-check-in-vm.sh run              # make app-check on HEAD, in the guest
scripts/app-check-in-vm.sh stop             # stop the guest; `remove` deletes it
```

**Setup.** `setup` clones the image, gives the guest a third of the Mac's cores and a quarter of
its memory (at most 6 and 8 GB) and a display of 1920 by 1080 points, and installs with Homebrew
each of uv, tmux and node that the guest's login shell does not find. The image has node 24; uv
and tmux are installed. Python 3.12 and the virtual environment come from `make venv` in the
guest, as on a Mac.

**A run.** `run` checks the commit named by `APP_CHECK_VM_REF` (default `HEAD`; uncommitted
changes are not sent). The commit is fetched into a bare repository in the work folder and from
there into a clone on the guest's own disk, so the result file names the commit as a run on a
Mac does, and the ignored build folders, `node_modules` and the virtual environment stay in the
guest between runs. The guest is started if it is stopped and stopped afterwards, unless
`APP_CHECK_VM_KEEP_RUNNING` is set. The run's folder is copied to
`$APP_CHECK_VM_WORK/results/<time>-<sha>/`: `result.json`, `review.html`, the screenshots and
`frontmost.jsonl` as the harness wrote them, with `log.txt` (the guest's output), `run.txt` (the
script's lines and timings), `guest.txt` (the guest's system and tools), the app in front on the
Mac through the run (`host-front.jsonl`, `host-front.json`) and the Mac's own `kyo serve`,
installed app and tmux servers before and after (`host-processes-*.txt`). What is read of the
Mac is recorded only. The command's exit status is that of `make app-check` in the guest.

**One run at a time.** A second command finds the guest in use, says which command holds it, by
which process and since when, and exits with 75; with `APP_CHECK_VM_WAIT` set to a number of
seconds it waits that long first. When two other guests in Tart's home are running, the command
names them and exits with 75, or waits as long. It exits with 69 when Tart, the image or a
volume holding `TART_HOME` or the work folder is missing, and with 70 when the guest does not
start or answer. `tests/test_kyo997_app_check_in_vm.py` checks the refusals against a stand-in
for `tart`.

**Measured on 2026-12-03**, on a Mac with 18 cores and 36 GB of memory, at the commit that
added the script:

| | What was found |
|---|---|
| Disk | The clone took no measurable space (`df` on the volume rose by 20 KB). `setup` added 486 MB. After the first run the volume's used space had risen by 5.4 GB from before the clone, and after the second by 4.6 GB; inside the guest the checkout with its builds is 408 MB and uv's Python and cache 117 MB, and the rest is the guest's own system writing to its disk. A run's results folder is about 10 MB |
| First run | 402 s in all, from a stopped guest with nothing built: 379 s from the guest answering, of which the harness's pytest run took 320 s |
| Later runs | 345 s in all from a stopped guest (326 s from the guest answering, of which pytest took 294 s), and 327 s with the guest left running by the run before (pytest 308 s) |
| The Mac's screen | In each run no process of Tart or of the guest was in front in about 3,000 samples, with the screen unlocked; in the guest the harness's own judgement found no process of the run in front |
| Results | Of 51 tests, 49 passed in the first run, 50 in the second and 51 in the third. Scenario C's fast quit failed in the first two (the server held no draft after the quit), and scenario L failed in the first (a start answered 502, because tmux 3.8 in the guest said "server exited unexpectedly", which `kyo serve` does not read as no server). A run on the Mac in the same hour passed both. Scenario C's failure was the scenario's: it typed and quit before the app had read the session's draft, so the app kept the text and restored it, with its line, and the server was read before the restored text was saved (KYO-1008). Scenario L's has not been explained |

**What a guest allows that the Mac's run does not**, from trials on the same day that are not
yet scenarios. In the guest, the check build started with `KYOSEI_CHECK_ACTIVATE` did not become
active by asking; a click posted to its title bar through the HID event tap made it the active
app with a key window, and key presses posted the same way then reached the composer. The image
already lets the Tart guest agent post events. An app in the guest can also use a `kyo serve` on
the Mac, which listens on the loopback address only, through an SSH tunnel to the guest: with the
guest's network interface taken down, and again with the tunnel's process killed, the check build
showed "Not live since" and its connection log recorded the unsatisfied path and the failed
reads, and once the interface was up and the tunnel answered again it returned to live within
11 seconds. The tunnel did not outlast the interface's cut and was started again.

**Scenario M: the connection cut** (`check/test_scenario_m.py`, KYO-1007). This scenario needs
the guest and is run from the Mac with its own command; `run` and `make app-check` skip it.

```
scripts/app-check-in-vm.sh cut-connection   # build HEAD's check build in the guest, run M here
```

The check build runs in the guest and its test server on the Mac, as in the trial above: the
harness's server (`kyo serve --port 0` over a temporary store, with a tmux server on a socket in
the run's directory) is offered in the guest at `127.0.0.1:47380` by `ssh -R`, with a key made
for the run, added to the guest's `authorized_keys` and removed when the scenario ends. The
scenario drives the app through a relay of its channel: each request is a file in the shared
folder, which a process in the guest (`python apps/apple/check/harness.py guest-app <folder>`)
passes to the app's channel, writing the answer beside it. The command needs this checkout's
virtual environment (`make venv`), since the Mac's side runs from it; it sends the commit to the
guest as `run` does, builds the check build there (`build.txt`), and writes the scenario's
`result.json` and review sheet under `check/` in the run's folder. `APP_CHECK_VM_PATCH` names a
patch that is applied to the guest's checkout before the build and never committed, such as
one that reverts a fix; the next run's checkout undoes it.

The app follows a live session; a prompt sent from it is held for that session and appears in
the chat. The connection is then cut, by taking the guest's network interface down or by
killing the tunnel, and once the app's connection log records the loss of the session's stream,
the session ends and another is started in the same project through the Start route. The
connection is restored, and the chat must show a live session that does not hold the first
session's prompt within 60 seconds, and a prompt sent from it must be held for the second
session. Each cut is made twice. In the first case the app was started on the project and took
its live session without being given one. In the second the session the app follows ended
while it was connected and it followed the one started next (KYO-966), so that the app holds
that session as chosen, as it also does for a session started from its Start button, opened
from History or from a link, or reached by `/clear` or `/resume`.

On 2026-12-03, with KYO-991's change to `SessionFeed.swift` reverted in the guest's checkout,
the first case passed for both cuts and the second failed for both: after the connection
returned, the app showed the first session as ended for the 60 seconds allowed, and the prompt
was held for it. On the commit as it stands all four passed, the chat following the second
session between 0.6 and 4.1 seconds after the tunnel answered again; the run took 143 seconds
from a stopped guest. The change to `run()` in KYO-991 is what makes the second case pass. A stream of the ended session
opened again after the cut carries no `session` event, as it does in scenario L, where the
suspended app's stream stayed open; and the first case passes without the change because an
app that holds no chosen session takes whichever session is live when it reads the project.
