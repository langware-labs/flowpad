# Diagram types for architecture situation reports (relationships, as-is/to-be, break points)

Note: a limited research budget meant several sources were checked only at summary level. Claims below without a fetched source are listed under Gaps. Catalogue entries marked "(practitioner knowledge)" are standard industry descriptions that I did not verify against a fetched primary source in this session.

## Which diagrams best show relationships between a handful of components (declarations, value stores, OAuth tokens, drivers, setup)?

### Takeaway
For 4 to 8 collaborating components, use a C4-style Container or Component diagram (boxes and labelled one-way arrows) for structure. Pair it with a sequence or dynamic diagram for the runtime path, for example setup, then token fetch, then driver call. Use an ER-style diagram only when the question is how the stored records relate.

### Cited Findings
- C4 has four levels (System Context, Containers, Components, Code) plus supplementary diagrams: System Landscape, Dynamic and Deployment. It is notation-independent. — [C4 model](https://c4model.com/)
- C4 notation rules:
  - Give every diagram a title that states its type and scope, and a key or legend covering shapes, colours, border styles, line types and arrowheads.
  - State each element's type, give it a short responsibility description, and name its technology.
  - Draw relationships as one-way and label them specifically. Avoid "Uses".
  - Keep colours consistent and readable for colour-blind readers and in black-and-white print.
  — [C4 notation](https://c4model.com/diagrams/notation)
- C4 accepts alternative visualisations, such as force-directed dependency graphs for large systems and zoomable tools like Ilograph. — [C4 notation](https://c4model.com/diagrams/notation)
- An architecture diagram answers "what connects to what", and an ADR answers "why the system took this shape". Link accepted ADRs to the diagrams they govern rather than embedding diagrams in them. — [Creately ADR guide](https://creately.com/creately-system-design/architecture-decision-records-adrs-templates-review/) (vendor blog, secondary)
- The Nygard ADR sections are Title, Status, Context, Decision and Consequences. MADR offers a full template and a minimal one. — [adr.github.io](https://adr.github.io), [MADR](https://github.com/adr/madr)

### Inferences
Catalogue (practitioner knowledge):

| Diagram | Best for | Use when | Pitfalls |
| --- | --- | --- | --- |
| C4 container/component | Static who-talks-to-whom | Any component map | Unlabelled arrows; mixing abstraction levels |
| UML component/class | Interfaces and types | Code-level contracts | Too much detail; needs a legend |
| ER diagram | Stored records and their cardinality (sources, tokens, configs) | Data ownership questions | Says nothing about runtime |
| Layered/onion | Allowed dependency direction | Showing a layering violation | Hides peer-to-peer flows |
| Dependency graph | Import or call edges, cycles | Finding coupling or cycles | Unreadable past about 30 nodes |
| Sequence/dynamic | Ordered runtime interactions | OAuth or setup flows, failure points | One scenario per diagram |
| Swimlane/BPMN | Handoffs between actors | Human plus system setup flows | Heavy notation |
| State machine | Lifecycle (for example needs setup, then connected, then failing) | Entities with status | State explosion |
| Data-flow diagram | Where data moves and is stored | Secrets and token paths, trust boundaries | No ordering |
| Wardley map | Evolution and build-vs-buy | Strategy, not code wiring | Misused as an architecture diagram |

- For declarations, value stores, OAuth tokens, drivers and setup, a good combination is:
  - one C4 component diagram with labelled arrows such as "reads scopes from" or "stores token in";
  - one sequence diagram of the setup and token path;
  - optionally, a state machine for the source's lifecycle.

### Gaps
- I fetched no primary Fowler, Google or AWS diagram guidelines. AWS Architecture Icons and Google Cloud diagram conventions were not verified.
- Structurizr and D2 docs were not fetched.

## How do teams show two parallel mechanisms doing the same job (duplication) and a proposed consolidation?

### Takeaway
Draw both mechanisms side by side in one diagram, in a shared visual style, so the reader can see the overlap. Then show the consolidated target as a separate diagram. If there are intermediate steps, add transition-state diagrams, in the style of the strangler fig pattern.

### Cited Findings
- Wardley practice: collect many maps so that the same component shows up on several of them. This makes duplication visible, and the process is iterative. — [Wardley doctrine: remove bias and duplication](https://wardleymaps.notion.site/Remove-bias-and-duplication-60049a914afa4d86a89e1d6cd6a943e4); [community thread](https://community.wardleymaps.com/t/phase-i-7-development-remove-bias-and-duplication/749)
- One community contributor argues that removing all duplication can raise global complexity through more interfaces. This is opinion, not doctrine. — [community thread](https://community.wardleymaps.com/t/phase-i-7-development-remove-bias-and-duplication/749)
- Maps can be used to agree who builds the shared piece, for example "this group will build the rules engine for all the other six groups". — [CIO.com](https://www.cio.com/article/3526687/an-introduction-to-wardley-value-chain-mapping.html)
- Strangler fig: build the new mechanism alongside the old one, find the seams, replace small parts first, and treat the transitional architecture that lets both coexist as temporary. — [Fowler, StranglerFigApplication](https://martinfowler.com/bliki/StranglerFigApplication.html)
- Ardoq models several future states as target states, target-state options or transition states. — [Ardoq help](https://help.ardoq.com/en/articles/532231-modeling-future-states-and-transition-architectures-in-ardoq)
- Visual Paradigm's TOGAF example shows a roadmap moving from scattered CRM systems to a consolidated CRM. — [Visual Paradigm TOGAF](https://togaf.visual-paradigm.com/?p=97)

### Inferences
- Use one colour per duplicate path, with both paths converging on the same job node, for example "obtain token". The duplication then reads as two arrows into one responsibility.
- For the consolidation, show (1) as-is with both paths, (2) a transition state where the old path is routed through the new one, and (3) to-be with the old path removed.

### Gaps
- I found no Stripe, Uber or Shopify engineering-blog example of a duplication diagram in this session.

## How do teams show "as-is vs to-be" and where things break (red annotations, gap overlays)?

### Takeaway
Two common forms are paired as-is and to-be diagrams with a gap-analysis table, and a single diagram with diff styling: added, removed, changed, broken. Diff styling must follow C4's legend and colour-blind rules, so a status should never be shown by colour alone.

### Cited Findings
- The as-is baseline is the starting point, and the target architecture frames the plan. LeanIX lets you switch between the current state, the changes and the target state. — [LeanIX target architecture](https://www.leanix.net/en/target-architecture)
- The planning direction can run either way: from the current state outward, or by drawing the future state first and deriving the gaps from it. — [LeanIX blog](https://www.leanix.net/en/blog/target-architecture-planning-1)
- A TOGAF gap-analysis table lists current components, target components, the gap and the value obtained. — [Visual Paradigm TOGAF](https://togaf.visual-paradigm.com/?p=97)
- Mermaid has no built-in diagram diff. Highlighting is done by hand with `classDef` plus `A:::cls` or `class A,B cls`. — [Mermaid styling guide](https://csp.gitbook.io/mermaid-4-beginners/chapter-2/5.1-styling-and-integrations)
- The third-party diagrams-js library renders colour-coded side-by-side diffs of added, removed and modified elements. It matches elements by node identity, so a renamed node counts as removed plus added. — [diagrams-js diff](https://diagrams-js-6i4.pages.dev/docs/guides/diagram-diff)
- Keep colour coding consistent, design for colour-blind readers and black-and-white print, and give every diagram a legend. — [C4 notation](https://c4model.com/diagrams/notation)

### Inferences
- Recommended conventions:
  - **Broken:** red border, with a dashed red edge for a broken relationship, plus a numbered callout that links to a table of break points.
  - **Removed:** grey with strikethrough or a dashed outline.
  - **Added:** green or bold outline.
  - Pair every colour with a second cue (dash pattern, icon or label) for colour-blind readers.
- For break points in a flow, a sequence diagram with an "X" or note at the failing step is often clearer than a structural diagram.

### Gaps
- I found no authoritative published standard for "red annotation" conventions. These are practitioner convention only.
- The page with Leo Simons' as-is/to-be guide had moved and was not read (https://lsimons.github.io/caseum/guides/as-is-to-be/).
