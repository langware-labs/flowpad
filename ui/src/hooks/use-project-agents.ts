import { Agent, ExpressionNode, Project, QueryFilter, QueryRequest } from '@sdk';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { useMemo } from 'react';

/** How many agent TILES a home surface will show. The two vibe heroes center
 *  their column inside `overflow-hidden`, so an unbounded grid does not scroll —
 *  it is silently clipped. The cap is a render trim, not a query limit: the home
 *  agent counters need the whole list, and one unbounded query shared by both is
 *  cheaper than a capped one plus an uncapped one. */
export const MAX_HOME_AGENTS = 8;

/** Where a project keeps its `Agent` assets, relative to its root. */
const AGENT_DIR = 'agentic-assets/agent';

/** The half-open `[<dir><sep>, <dir><next>)` pair `Entity.assets_by_path` uses
 *  server-side, where `next` is the codepoint after the separator — so a dir
 *  matches exactly its strict descendants. */
function prefixRange(dir: string, sep: string, next: string): ExpressionNode {
  return new ExpressionNode({
    op: '$AND',
    operands: [
      new ExpressionNode({ op: '$GE', operands: ['asset_ref', `${dir}${sep}`] }),
      new ExpressionNode({ op: '$LT', operands: ['asset_ref', `${dir}${next}`] }),
    ],
  });
}

/**
 * Every `asset_ref` prefix range a stored row may match for `dir`, which arrives
 * from `context_roots` in canonical POSIX form (`C:/Users/…` on Windows).
 *
 * **One range per SEPARATOR SPELLING, and they are OR'd** — the rule
 * `Entity.assets_by_path` already states server-side, for the same reason: the
 * comparison is lexical, so a range only matches rows written in its own form,
 * and on Windows BOTH forms are in the data. The indexer writes `asset_ref`
 * through pathlib (backslashes) while `context_roots` and the other producers
 * write `canonical_posix_path`. A POSIX-only range therefore matched nothing on
 * Windows — `\` (0x5C) sorts past the `0` (0x30) that closes it — so a
 * project's agents were invisible on its homes there while the identical
 * project worked on macOS.
 *
 * Only a drive-lettered or UNC root gets the second range: those are the paths
 * pathlib spells with `\`, and a POSIX root has no other spelling to add.
 */
function underDir(dir: string): ExpressionNode[] {
  // "/" is 0x2F -> "0"; "\" is 0x5C -> "]".
  const ranges = [prefixRange(dir, '/', '0')];
  if (/^(?:[A-Za-z]:\/|\/\/)/.test(dir)) ranges.push(prefixRange(dir.replace(/\//g, '\\'), '\\', ']'));
  return ranges;
}

/**
 * The `Agent` assets this project can launch — its own, plus every agent
 * supplied by a project added to it as a dependency (a vendor help desk
 * shipping a support agent is the motivating case).
 *
 * NOT `SubAgent` (`.claude/agents/*.md`): that is the provider-owned prompt
 * asset `useVibeAgents` lists, which has no avatar and nothing to launch.
 *
 * **Membership is by PATH, not by `project_id`.** An agent the indexer
 * discovered inside an attached checkout is walked as a `scope="user"` root
 * with no project, so it carries `project_id = null` (or, if the checkout
 * happens to sit under an umbrella project's mount, that unrelated project's
 * id). A `project_id` match therefore cannot see a desk's agents at all — and
 * misses some of the project's OWN agents too, since only the create path
 * writes the `is_child` edge a project-scoped query walks. An asset_ref under
 * one of `project.context_roots` is what actually means "this project can use
 * it", which is why those roots come from the server rather than being
 * re-derived here.
 *
 * The range tree is built client-side rather than called through
 * `/assets/by-path` because that route returns a slim projection — no `avatar`,
 * `title` or `enabled`, which is most of what a tile renders — and is a one-shot
 * read with no subscription. `$OR` of `$AND`, never `$IN`: the client-side
 * re-validator that keeps a watched query live only evaluates `$IN` in its
 * array-field (`$PROP`) form, so a scalar `$IN` would silently stop new agents
 * from appearing until a refetch. Range leaves re-validate correctly, so a desk
 * attached while home is open makes its tile appear on its own.
 *
 * The request must also be IDENTICAL across mounts: `VibeSwap` keeps both home
 * branches mounted (`display:none`, not a conditional), so the strip mounts
 * twice at once on `/`. `QueryRequest.key` is built from `type`/`query`/`scope`
 * — `name` is not part of it — so matching those three is what makes the two
 * share one fetch and one subscription.
 */
export function useProjectAgents(project?: Project | null, options?: { enabled?: boolean }) {
  // Content-keyed: the roots drive both the query and its identity, and a fresh
  // array each render would rebuild the request forever.
  const rootsKey = (project?.context_roots ?? []).join('|');
  const enabled = (options?.enabled ?? true) && rootsKey.length > 0;
  const request = useMemo(
    () => {
      const roots = rootsKey ? rootsKey.split('|') : [];
      return new QueryRequest({
        type: Agent.type,
        scope: [],
        name: `projectAgents:${project?.id ?? 'none'}`,
        // `order_by`/`limit` belong INSIDE QueryFilter: `QueryFilter.parse`
        // wraps a bare dict wholesale into `match`, so a top-level key would
        // silently become a field predicate matching nothing. Alphabetical, not
        // created-date — a launcher that reshuffles as agents are added is
        // disorienting.
        query: new QueryFilter({
          // Only each root's own agent folder: a root is a whole checkout, and a
          // package checkout can carry other agents deeper down (the bundled
          // system assistant, build/ copies, worktrees, test fixtures) that are
          // not the package's to offer.
          match: new ExpressionNode({
            op: '$OR',
            operands: roots.flatMap((root) => underDir(`${root}/${AGENT_DIR}`)),
          }),
          order_by: { name: 'asc' },
        }),
      });
    },
    // Keyed on the joined string, not on a split array rebuilt from it — the
    // array was only ever derived. `project?.id` stays because the request's
    // `name` embeds it, though it cannot change `QueryRequest.key`.
    [rootsKey, project?.id],
  );
  const { data: agents = [], isLoading } = useEntitiesQuery<Agent>(request, { enabled });
  return { agents, isLoading: enabled && isLoading };
}

const LISTED = new QueryRequest({
  type: Agent.type,
  scope: [],
  name: 'listedAgents',
  query: new QueryFilter({ match: { listed: true }, order_by: { name: 'asc' } }),
});
const NONE: Agent[] = [];

/** The agents that come with Flowpad and stand among a project's own, after them (`agent.json` `listed`). */
export function useListedAgents(options?: { enabled?: boolean }): Agent[] {
  const { data = NONE } = useEntitiesQuery<Agent>(LISTED, options);
  // A copy of one is the project's own agent, and is listed as that.
  return useMemo(() => data.filter((agent) => agent.shipped), [data]);
}

/**
 * Append Flowpad-shipped `listed` agents after `own`, skipping any id already
 * present in `own`. A system project that owns a shipped listed agent (such as
 * `@flowpad_assistant` and `icon-builder`) returns it in both `useProjectAgents`
 * and `useListedAgents`; deduplicating by id keeps it from rendering twice with
 * a duplicate React key.
 */
export function withListedAgents(own: readonly Agent[], listed: readonly Agent[]): Agent[] {
  const seen = new Set(own.map((agent) => agent.id));
  const result = [...own];
  for (const agent of listed) {
    if (seen.has(agent.id)) continue;
    seen.add(agent.id);
    result.push(agent);
  }
  return result;
}
