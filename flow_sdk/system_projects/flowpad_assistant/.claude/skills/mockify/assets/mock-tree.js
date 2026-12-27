/* mockify mock tree — the run-time side of scripts/tree.py. Inlined by build_mock.py BEFORE journey-bar.js.
 * It reads what tree.py compiled (window.MOCKIFY.tree: the screens, and the nodes in walk order) and holds the ONE
 * position in it. It decides nothing and never moves by itself: every move is a call made by a click or a key. */
(() => {
  const T = (window.MOCKIFY || {}).tree || {};
  const nodes = T.nodes || [], at = new Map(nodes.map((n, i) => [n.id, i]));
  const screens = new Map((T.screens || []).map((s) => [s.id, s]));
  const subs = new Set();
  let i = 0;
  const move = (n, how) => {
    if (n < 0 || n >= nodes.length) return false;
    i = n;
    subs.forEach((fn) => fn(mock, how));
    return true;
  };
  // Where a button of the current screen leads, as an index; -1 when it is not part of the mock.
  const target = (buttonId) => {
    const here = nodes[i];
    if (!here) return -1;
    if (buttonId === here.highlight) return i + 1;                                                    // the way on
    const same = nodes.findIndex((n) => n.screen === here.screen && n.highlight === buttonId);        // another node shows this press
    if (same >= 0) return same + 1;
    const opens = (screens.get(here.screen)?.buttons || []).find((b) => b.id === buttonId)?.opens;    // e.g. a "back" link
    return opens ? nodes.findIndex((n) => n.screen === opens) : -1;
  };
  const mock = {
    vars: T.vars || [], screens: [...screens.values()], nodes,
    screenOf: (n) => screens.get(n?.screen) || null,
    get index() { return i; },
    get current() { return nodes[i] || null; },
    get canNext() { return i < nodes.length - 1; },
    get canBack() { return i > 0; },
    next() { return move(i + 1, 'next'); },          // the next node of the walk
    back() { return move(i - 1, 'back'); },          // the previous one
    reset() { return move(0, 'reset'); },
    go(id, how = 'go') { return at.has(id) ? move(at.get(id), how) : false; },
    target: (buttonId) => nodes[target(buttonId)] || null,
    click(buttonId) { return move(target(buttonId), 'click'); },   // false: not part of this mock
    indexOf: (id) => (at.has(id) ? at.get(id) : -1),
    firstOf: (screenId) => nodes.find((n) => n.screen === screenId) || null,
    onChange(fn) { subs.add(fn); return () => subs.delete(fn); },
  };
  window.mock = mock;
})();
