// session-link — how a page a skill wrote reaches the session that asked for it. Inlined into the page by the
// skill's builder (mockify's build_mock.py, askit's askit.py), BEFORE the page's own script; needs nothing but
// the Flowpad SDK module the page already imported.
//
//   FlowpadSessionLink.sendFile(sdk, processId, { name, text, note })   -> Promise<path>
//   FlowpadSessionLink.copyText(text)                                   -> Promise<void>
//   FlowpadSessionLink.stampedName(prefix)                              -> '<prefix>-<time>.md'
//
// A page names its session by an id written INTO the page — never by the tab's address, which a tab can lose.
window.FlowpadSessionLink = (() => {
  // The text goes as a FILE in the session's input folder, and the session gets ONE line pointing at it — the
  // app's own attachment convention. A multi-line prompt typed into a terminal session lands in its input box
  // and is never submitted. `note(path)` returns that line.
  async function sendFile(sdk, processId, { name, text, note, type = 'text/markdown' }) {
    if (!sdk) throw new Error('this page is not opened in Flowpad');
    if (!processId) throw new Error('the page names no session');
    const [proc, dir] = await Promise.all([
      sdk.dataManager.getByTypeId(new sdk.TypeId('agentic_process', processId)).catch(() => null),
      sdk.dataManager.callAction(new sdk.ActionInfo('input-dir', 'agentic_process', processId, 'GET')).catch(() => null),
    ]);
    if (!proc) throw new Error(`session ${processId} not found`);
    if (!dir?.abs_path || !dir?.compute_node_id) throw new Error("could not find the session's input folder");
    const uploads = await sdk.fsStore.getState().uploadFiles(new sdk.TypeId(dir.compute_node_id), dir.abs_path, [new File([text], name, { type })]);
    await Promise.all(uploads.map((u) => u.waitForCompletion()));
    const path = `${dir.abs_path}/${name}`;
    // submit = type the line, then a discrete Enter: a queued line can land in a terminal's input box unsent.
    await proc.submit(note(path));
    return path;
  }

  // The selected-textarea copy goes first: it runs inside the click, and works in Flowpad's preview frame, which
  // has no clipboard permission (there the clipboard API rejects, or never answers when the frame lacks focus).
  async function copyText(text) {
    const ta = Object.assign(document.createElement('textarea'), { value: text });
    ta.style.cssText = 'position:fixed;opacity:0';
    document.body.append(ta); ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch { ok = false; }
    ta.remove();
    if (ok) return;
    if (!navigator.clipboard?.writeText) throw new Error('the browser refused to copy');
    await navigator.clipboard.writeText(text);
  }

  // `<prefix>-<now, to the second>.md`: a name that sorts by time and never collides with the send before it.
  const stampedName = (prefix) => `${prefix}-${new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)}.md`;

  return { sendFile, copyText, stampedName };
})();
