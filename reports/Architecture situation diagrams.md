# Ten charts that make the credentials tangle obvious

Show this situation as a **set of small charts that each answer one question**, not as one big architecture poster. Start with a C4 component map that draws both sign-in mechanisms converging on the same job, "obtain a token". Follow it with a failing sequence for the Gmail-for-Me case. Then show a capability matrix where the duplication sits in one column, and finish with an as-is, transition and target trio. The research agrees on three things. First, choose the form by the question: a matrix for duplication, twin routes for parallel paths, a swimlane or sequence for a failing step, small multiples for variants. Second, label every relationship with a specific one-way verb inside a titled and keyed diagram ([C4 notation](https://c4model.com/diagrams/notation)). Third, grey everything and put one accent on the problem ([Tableau, "Where are your eyes drawn?"](https://www.tableau.com/de-de/blog/where-are-your-eyes-drawn-45392)). Chartit's house style already fits this: facts in the file, colour owned by the editor, and focus highlight as the single accent. The one rule to add is that a status is never shown by colour alone. A broken or removed element also gets a dash, badge or label, because C4 requires charts that read for colour-blind viewers and in black-and-white print ([C4 notation](https://c4model.com/diagrams/notation)). The ten charts below are mapped to chartit formats. Six are C4, sequence or flowchart, which chartit renders natively. The matrix and metro forms need a mermaid or excalidraw workaround, which this report flags where it applies.

## Pick the form by the question, not by the system

The notes catalogue about ten architecture forms. Each one is strong for one question and weak for the others. A C4 container or component diagram answers "who talks to whom". A sequence or dynamic diagram answers "in what order, and where does it fail", and it covers one scenario per chart. An ER diagram answers "which stored record owns what" but says nothing about runtime. A state machine answers "what lifecycle does a source go through". The recommended core for a system built from declarations, value stores, OAuth tokens, drivers and setup is one C4 component map with verbs like "reads scopes from" and "stores token in", one sequence of the setup-and-token path, and optionally a lifecycle state machine ([C4 model](https://c4model.com/)). C4 is notation-independent. It requires a title that states the diagram's type and scope, a legend, an element type and technology on every box, and relationships that are **one-way and specifically labelled, never "Uses"** ([C4 notation](https://c4model.com/diagrams/notation)).

Information-design research adds forms that architecture practice tends to skip. A component-by-capability grid makes duplication literal, because a column with several marks *is* "several things doing one job". Node-link diagrams lose accuracy quickly as density grows, even at about 20 nodes, while matrices are slower for following a path ([Okoe, Jianu, Kobourov](https://arxiv.org/pdf/1709.00293.pdf)). A 557-participant replication found that neither form wins overall, so the choice depends on the task ([arXiv 1709.00293](https://ar5iv.labs.arxiv.org/html/1709.00293)). Small multiples answer Tufte's "compared to what?" by enforcing comparisons between variants ([Small multiple](https://www.wikipedia.org/wiki/Small_multiple)). Pew warns they take longer for a lay audience to absorb, so keep the panel count low ([Pew Decoded](https://www.pewresearch.org/decoded/2018/12/20/how-pew-research-center-uses-small-multiple-charts/)). For a journey that fails at one step, a service blueprint's **line of visibility** separates what the user sees from the backstage component that actually broke ([NN/g Service Blueprints](https://nngroup.com/articles/service-blueprints-definition/)).

## Draw duplication as two arrows into one responsibility

Practice for duplication and consolidation is consistent. Draw both mechanisms side by side in a shared style so the overlap is visible. Draw the consolidated target as a separate chart. Add transition states between them, as in the strangler fig pattern: build the new path alongside the old one, replace the old one at its seams, and treat the coexistence architecture as temporary ([Fowler](https://martinfowler.com/bliki/StranglerFigApplication.html)). Enterprise tools model this explicitly. Ardoq has target states, target-state options and transition states ([Ardoq](https://help.ardoq.com/en/articles/532231-modeling-future-states-and-transition-architectures-in-ardoq)). LeanIX toggles between current, changes and target ([LeanIX](https://www.leanix.net/en/target-architecture)). A TOGAF gap table lists, per component, the current state, the target, the gap and the value obtained ([Visual Paradigm TOGAF](https://togaf.visual-paradigm.com/?p=97)). That table is exactly what chartit's per-chart Table view can hold.

One counterpoint matters for this system. A Wardley community contributor argues that removing all duplication can increase global complexity through extra interfaces ([community thread](https://community.wardleymaps.com/t/phase-i-7-development-remove-bias-and-duplication/749)). The target chart should therefore show that merging the two paths removes a seam and does not add one. In practice, the driver's `auth.connector` becomes a declaration that is satisfied through the same credential sign-in, not a third adapter. There is no published standard for "red means broken" annotation; it is practitioner convention ([C4 notation](https://c4model.com/diagrams/notation)). Use it, but pair it with a second cue.

## The ten charts, concrete for Flowpad

Each recommendation names its boxes and the story it tells. "Focus" means chartit's highlight, which is the one accent colour. Everything else stays in the neutral, colour-by-kind palette the editor owns.

### 1. Situation map: who holds what (C4 component)

**What it shows:** The six kinds and their one-way relationships, all inside a "This machine (instance)" boundary:

- *Credential* (declaration, `CredentialSpec`, project asset);
- *Secret store* (instance-scoped values);
- *OAuth connection / token* (`token_for`);
- *Data driver* (`agentic-assets/data_driver/<name>/`, with `auth.connector`);
- *Data source* (`data_source.json`, scope Me or Project);
- *Project setup* wizard.

The edges are "declares need for" (Credential → Project), "value kept in" (Credential → Secret store), "asks token from" (Data source → OAuth token), "requires connector" (Driver → OAuth), "instantiates" (Driver → Data source), and "fills" (Setup → Secret store). Each box carries a hover note with its file path. **Why it works:** C4 component level is the recommended form for 4 to 8 collaborating components, and labelled one-way verbs are its central rule ([C4 notation](https://c4model.com/diagrams/notation)). **Format:** `c4`, with Me scope and Project scope drawn as two boundaries.

### 2. Two roads to one token (C4, duplication focus)

**What it shows:** Chart 1, filtered to the sign-in story. Road A runs *Driver manifest `auth.connector`* → *connector sign-in* → *OAuth token*. Road B runs *Credential (oauth sign-in way)* → *Setup sign-in* → *token in secret store*. Both converge on one responsibility node, "obtain Google token". Road A is badged `migrating`. **Why it works:** two mechanisms in a shared style converging on one job makes duplication read as "two arrows into one box", which is the side-by-side practice the sources recommend ([Fowler](https://martinfowler.com/bliki/StranglerFigApplication.html); [Wardley doctrine](https://wardleymaps.notion.site/Remove-bias-and-duplication-60049a914afa4d86a89e1d6cd6a943e4)). **Format:** `c4`, with `ref` from chart 1's OAuth box.

### 3. Where Gmail-for-Me breaks (sequence)

**What it shows:** The participants are User, Data Source dialog, DataSource.save (scope=Me), Driver `gmail`, the token lookup, and Secret store. The steps are: the user picks Me; the source is saved outside any project; at first sync the driver asks for the Google token; the lookup searches the place Road B wrote to (the project's credential sign-in); the token is not found; the source parks as "needs setup". The failing return carries a note. **Why it works:** a sequence diagram covers one scenario and is the clearest way to show a failure point. An X or note at the failing step beats a structural chart for "where it breaks" (notes inference from the [C4 catalogue](https://c4model.com/)). **Format:** `sequence`, with the lookup step focused and its hover note citing the code path.

### 4. Capability matrix: mechanisms x jobs (mermaid/Table)

**What it shows:** The rows are the mechanisms: driver `auth.connector`, credential oauth way, credential secret value, `token_for`, `instance_settings`, and the setup wizard. The columns are the jobs: declare need, collect consent, store token, refresh, resolve at sync, and scope (Me/Project). A filled cell means "does this job". Two filled cells under "collect consent" and "resolve at sync" are the duplication. An empty "scope Me" cell on the credential row is the gap. **Why it works:** a grid shows duplication as a column of marks, and matrices beat node-link diagrams once the graph is dense ([Okoe et al.](https://arxiv.org/pdf/1709.00293.pdf)). This chart's strength for the job is inferred, because no empirical study of capability matrices was found. **Format:** chartit has no native matrix, so use chartit's **Table view** as the primary rendering and a `mermaid` block or `excalidraw` grid as the visual. This is the one recommendation that strains the toolset.

### 5. Token lookup decision (flowchart)

**What it shows:** The questions a sync asks: "Does the driver declare `auth.connector`?" → "Is the source scoped to Me or to a Project?" → "Is there a credential with an oauth way in that scope?" → "Is there a stored token?" The outcomes are *sync*, *needs setup*, and *silently empty*. The Me/no-credential branch is focused. **Why it works:** this is the same failure as chart 3, shown as a decision rule. It shows *every* path, not just the one in the scenario, which answers "which other sources break the same way?" Chartit's flowchart is designed for short questions and outcomes. **Format:** `flowchart`.

### 6. Records and ownership (mermaid ER)

**What it shows:** DataDriver 1—* DataSource. DataSource *—1 owner scope (User | Project). Project 1—* Credential. Credential 1—0..1 secret value. Connection 1—* token. The missing relationship, "DataSource(Me) → Credential", is a dashed edge with a note. **Why it works:** an ER diagram is the form for "which stored record owns what". The break here is a missing foreign path, which only a data-shaped chart shows ([C4 catalogue, notes](https://c4model.com/)). **Format:** `mermaid` (erDiagram).

### 7. Source lifecycle (mermaid state)

**What it shows:** the states *draft* → *saved* → *needs setup* ⇄ *signing in* → *connected* → *syncing* → *failing*/*parked*. Gmail-for-Me gets stuck in a loop between *needs setup* and *signing in*: the sign-in succeeds but writes the token where the source never looks. **Why it works:** a state machine is the form for an entity with a status. A loop the user cannot leave is the most memorable way to show a "never finds" bug ([C4 catalogue, notes](https://c4model.com/)). **Format:** `mermaid` (stateDiagram).

### 8. The user's journey vs the backstage (flowchart as swimlane/blueprint)

**What it shows:** The columns are the steps: Add source → choose Me → Sign in with Google → see "Connected" → wait for mail → nothing. The top lane is what the user sees; below the line of visibility are DataSourceDialog, DataSource.save, the credential sign-in and the token lookup. Every step is grey except the last, which is focused, with the backstage cause underneath it. **Why it works:** a journey map shows *where* it hurts, and a service blueprint's line of visibility shows *why* ([NN/g Journey Mapping](https://www.nngroup.com/articles/journey-mapping-101/); [NN/g Service Blueprints](https://nngroup.com/articles/service-blueprints-definition/)). This is the chart for a non-engineer reader. **Format:** `flowchart` with lanes. `excalidraw` works if a freer layout is wanted.

### 9. Same source, three scopes (small multiples, C4 x3)

**What it shows:** Three identical mini-maps for a Gmail source saved for **Me**, for a **Project**, and for a project received from a teammate. Each shows Driver → Source → lookup → token, and only the Me panel has the broken edge. **Why it works:** small multiples answer "compared to what?", and the inconsistency is the one panel that differs ([Small multiple](https://www.wikipedia.org/wiki/Small_multiple)). Three panels stays under Pew's overload threshold ([Pew](https://www.pewresearch.org/decoded/2018/12/20/how-pew-research-center-uses-small-multiple-charts/)). **Format:** three `c4` charts in sequence, or one `architecture` chart with three groups.

### 10. As-is → transition → target (C4 with badges, plus gap Table)

**What it shows:**

- **As-is:** chart 2, both roads, with Road A badged `migrating`.
- **Transition:** `auth.connector` is reinterpreted as "this driver needs a credential with an oauth way", resolved through the credential path. Road A's sign-in UI is dashed and removed.
- **Target:** one road, badged `target`. A driver declares its need, a credential sign-in satisfies it in the source's own scope (Me or Project), and `token_for` resolves it.

The Table view holds the TOGAF gap table: current, target, gap, value. **Why it works:** strangler-fig transition states plus a gap table is the documented way to present a consolidation ([Fowler](https://martinfowler.com/bliki/StranglerFigApplication.html); [Ardoq](https://help.ardoq.com/en/articles/532231-modeling-future-states-and-transition-architectures-in-ardoq); [Visual Paradigm TOGAF](https://togaf.visual-paradigm.com/?p=97)). **Format:** `c4`, three charts linked by `ref`, using the `migrating`/`target` badges.

## Styling rules that keep each chart honest

Chartit's house style matches the research, with two additions. Tufte's data-ink principle and Cairo's "truthful first" support keeping facts in the file and leaving decoration to the editor ([data.europa.eu](https://data.europa.eu/apps/data-visualisation-guide/chart-junk-and-data-ink-origins); [Cornell INFO3312](https://info3312.infosci.cornell.edu/notes/great-viz.html)). Colour per kind with neutral links is Few's one-hue restraint applied to diagrams ([Bullet graph](https://en.wikipedia.org/wiki/Bullet_graph)). Focus highlight is Knaflic's single pre-attentive cue. Run her test on each chart: look away, look back, and check that your eyes land on the break ([Tableau](https://www.tableau.com/de-de/blog/where-are-your-eyes-drawn-45392)).

The first addition is to **double-code status**. A broken edge is red *and* dashed *and* labelled. A removed element is grey *and* struck through. This follows C4's colour-blind and monochrome rule ([C4 notation](https://c4model.com/diagrams/notation)). The second addition is a caution. Decluttering and focus did not measurably increase how much readers *trusted* a chart ([Ajani et al.](https://par.nsf.gov/servlets/purl/10350268)). Credibility has to come from the hover notes pointing at real code paths and from the Table view listing facts, not from polish. Avoid the metro-map metaphor here even though it shows parallel lines well: readers infer properties the data does not have ([Haverkort](https://www.ruhr-uni-bochum.de/schematicmapping/papers/smw-haverkort.pdf)).

## Conclusion

Present them in this order:

1. **Situation map (1)**, to orient the reader.
2. **User journey (8)**, to make the pain concrete.
3. **Failing sequence (3)**, to show the exact break.
4. **Three-scope small multiples (9)**, to prove the break is about scope.
5. **Two roads (2)**, to reveal why: two mechanisms.
6. **Capability matrix (4)**, to quantify the duplication.
7. **Decision flowchart (5)** and **ER (6)**, for engineers who want every path and the missing relationship.
8. **Lifecycle (7)**, to explain the "needs setup" loop users report.
9. **As-is → transition → target (10)**, to close on the decision.

The order runs symptom, then cause, then structure, then fix. Charts 1, 2 and 10 alone make a five-minute version.

The broader point is that "two parallel mechanisms" and "Gmail-for-Me never finds its sign-in" are one finding seen at two altitudes. The scope bug exists because the two roads write and read tokens in different places. A deck that links charts 3 and 2 through `ref` makes that causality navigable rather than asserted. The weakest part of the toolset is the duplication matrix: chartit has no native grid. If this kind of situation report recurs, a matrix format, or a Table view that can be promoted to a rendered heatmap, is the most valuable missing format.
