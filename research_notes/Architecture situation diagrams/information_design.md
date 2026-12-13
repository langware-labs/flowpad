# Information-design chart types for explaining a complex system's situation simply

## Which forms make duplication and inconsistency instantly visible (5 checks doing one job, 2 parallel paths)?

### Takeaway
Grid forms (component x capability matrix/heatmap, adjacency matrix) make duplication visible as a row or column holding several marks. Flow forms (sankey/alluvial, metro map) make parallel paths visible as two bands or lines running between the same endpoints. Node-link diagrams are the weakest for this once the graph is dense.

### Cited Findings
- **FT Visual Vocabulary** sorts charts into nine families: deviation, correlation, ranking, distribution, change over time, magnitude, part-to-whole, spatial, flow. Its "Flow" family (waterfall, sankey, chord, network) is for "movement between states or conditions". The poster credits the Graphic Continuum (Schwabish & Ribecca). — [FT Visual Vocabulary PDF](https://awdee.ru/wp-content/uploads/2016/11/Visual-vocabulary.pdf); [GIJN summary](https://gijn.org/resource/document-of-the-day-visual-vocabulary/) (the official ft.com/vocabulary and GitHub chart-doctor pages returned 503 when fetched)
- **Sankey** shows directed, weighted flows from source nodes to target nodes. **Alluvial** shows how items are spread across categories, or move between them across stages. The distinction "is a bit blurry". Most sankeys flow one way, so loops (a flow going back upstream) break the standard layout. — [data.europa.eu viz guide](https://data.europa.eu/apps/data-visualisation-guide/sankey-and-alluvial-diagrams)
- **Adjacency matrix vs node-link:** Ghoniem et al. found that which one works better depends on network size and density. Node-link diagrams degrade as nodes are added and do badly on dense graphs, even at about 20 nodes. Matrices are slower for path-finding. — [Okoe, Jianu, Kobourov (arXiv 1709.00293)](https://arxiv.org/pdf/1709.00293.pdf); [TVCG18 PDF](https://smsf.cs.arizona.edu/~kobourov/NL-AM-TVCG18.pdf)
- A crowdsourced replication (557 participants, real network) found node-link more accurate on 5 of 10 tasks and less accurate on 2. No form wins everywhere; the result depends on the task. — [same](https://ar5iv.labs.arxiv.org/html/1709.00293)
- Hybrid forms (NodeTrix) embed matrices for dense clusters inside a node-link layout. — [NodeTrix](https://arxiv.org/pdf/0705.0599)
- **Small multiples:** Tufte: "At the heart of quantitative reasoning is a single question: Compared to what?" Small multiples answer it "by visually enforcing comparisons of changes, of the differences among objects, of the scope of alternatives" (*Envisioning Information*). — [Wikipedia: Small multiple](https://www.wikipedia.org/wiki/Small_multiple)
- Pew's caution on small multiples: they take longer to absorb and can overwhelm a non-specialist audience. — [Pew Decoded](https://www.pewresearch.org/decoded/2018/12/20/how-pew-research-center-uses-small-multiple-charts/)
- **Metro map metaphor (Nesbitt, IV 2004):** preliminary studies suggest it gives readers a better first-impression mental model of abstract data. Haverkort warns that a metaphorical map borrows only some conventions of real metro maps, so readers may infer things that are not true. — [Survey arXiv 2208.07301](https://arxiv.org/pdf/2208.07301); [Haverkort, metaphorical metro maps](https://www.ruhr-uni-bochum.de/schematicmapping/papers/smw-haverkort.pdf)
- **Concept maps (Novak & Cañas 2006):** "graphical tools for organizing and representing knowledge". They are node-link diagrams with labeled relationships, the most general concepts at the top. — [Wikipedia: Concept map](https://www.wikipedia.org/wiki/Bubble_map); [Novak](https://www.wikipedia.org/wiki/Joseph_D._Novak)

### Inferences
Per-form catalogue: what each shows best, when to use it, and its pitfalls. These are synthesised from the findings above plus standard practice; claims that no source above supports are marked.
- **Component x capability matrix / heatmap** (rows = components or checks, columns = jobs or capabilities, a filled cell = "does this job"). Best form for duplication: a column with 5 filled cells *is* "5 checks doing one job". An empty column shows a gap. Mixed fill styles in one column show inconsistency. Pitfalls: row/column order decides whether the pattern is visible, so sort or cluster. Too many colours make it unreadable; use one hue with one accent. (No dedicated primary source found for this exact form; it is the adjacency-matrix logic applied to two different sets.)
- **Adjacency matrix:** use over node-link once there are more than about 20 nodes or many edges (density finding above). Duplicate edges and symmetric gaps show up as cell patterns. Pitfall: following a path is slow, so annotate the key path.
- **Node-link:** good for small, sparse graphs and path-following. With 2 parallel paths, draw them as visually twin routes. Pitfall: hairball once the graph is dense.
- **Sankey/alluvial:** show volume through paths ("80% of requests go via path B"). Two bands that split and re-merge show a redundant parallel path. Pitfalls: loops, too many nodes, and readers mistaking it for a different chart type.
- **Metro/tube map:** lines = paths or flows, stations = components, interchanges = shared components. Two lines running side by side between the same stations reads instantly as duplication. Pitfall: the metaphor leaks (readers may assume geography or timing).
- **Small multiples:** the same mini-diagram repeated per variant (per client, per environment). Inconsistency shows up as the one panel that differs. Pitfall: too many panels for a lay audience.
- **Concept map:** explains how the ideas relate (vocabulary, ownership). Weak at showing quantity or duplication.
- **Traffic-light scorecard:** a fast status summary per component. Pitfalls are covered under the principles question.

### Gaps
- No primary source found that evaluates "capability coverage matrices" empirically. Their strength here is inferred.
- The official FT Visual Vocabulary page could not be fetched (503). The category list comes from secondary summaries and the mirrored PDF.

## Which forms best show a user journey failing at a specific step?

### Takeaway
A journey map (phases with actions, thoughts and emotions) shows *where* the experience breaks. A service blueprint, or a swimlane below the "line of visibility", shows *why*: which backstage component failed. Annotating the failing step with a single accent colour makes it pop out.

### Cited Findings
- NN/g: "A journey map is a visualization of the process that a person goes through in order to accomplish a goal." Its parts: actor (one per map), scenario and expectations, journey phases, actions/mindsets/emotions (the emotions form one line of highs and lows), and opportunities with owners and metrics. — [NN/g Journey Mapping 101](https://www.nngroup.com/articles/journey-mapping-101/)
- NN/g on which map to use: a single product task fits a user flow; backend operations fit a **service blueprint**. Pitfalls: mixing actors in one map, weak or unlabeled evidence, over-detailed action logs, inferred emotions, and treating the artifact itself as the goal. When agents act for people, the map should show the agents' activities, obstacles and approval points. — [NN/g](https://www.nngroup.com/articles/journey-mapping-101/)
- Service blueprint (NN/g): tied to a specific journey, with three lines: the line of interaction, the **line of visibility** (frontstage above it, backstage below), and the line of internal interaction. It originates with Shostack's 1984 HBR article. — [NN/g Service Blueprints](https://nngroup.com/articles/service-blueprints-definition/); [Wikipedia](https://www.wikipedia.org/wiki/Service_blueprint)
- Practitioner variant: let the line of visibility dip at the stages where the customer can see backstage work. — [Medium: Hacking Service Blueprints](https://medium.com/@camerontw/hacking-service-blueprints-d1fcc526138e)

### Inferences
- For "a journey failing at step N": draw a horizontal swimlane with steps as columns and actors/components as lanes. Grey out every step, mark step N in red, and add a callout beneath it naming the backstage cause. The emotion line on a journey map gives the "here it hurts" dip for free.
- A sankey of the funnel (users entering each step, with drop-off bands) quantifies the failure point. Combine it with the journey map when the numbers exist.

### Gaps
- I did not fetch NN/g's dedicated swimlane or user-flow article. The swimlane guidance here is inferred from the service-blueprint structure.

## Principles for simplicity (Tufte, Few, Cairo, Nussbaumer Knaflic): emphasis, pre-attentive color, annotation

### Takeaway
Strip non-data ink, use one pre-attentive signal (colour, size, position) to point at the problem, and test it with the "where are your eyes drawn?" check. Prefer a single hue with varying intensity over rainbow or traffic-light schemes. Truthfulness comes first.

### Cited Findings
- Tufte's data-ink ratio is data ink divided by total ink. Chartjunk is "ink that does not tell the viewer anything new". Maximise the ratio "within reason". Few called Tufte's chartjunk definition "too loose", and critics note that applying the ratio literally gives bad results. — [data.europa.eu](https://data.europa.eu/apps/data-visualisation-guide/chart-junk-and-data-ink-origins); [Wikipedia: Chartjunk](https://www.wikipedia.org/wiki/Chartjunk); [arXiv 2009.02634](https://arxiv.org/pdf/2009.02634)
- Sparklines (Tufte, 2006): "data-intense, design-simple, word-sized graphics" embedded in text or tables. They suit a scorecard row. — [Wikipedia: Sparkline](https://www.wikipedia.org/wiki/Sparkline)
- Few: gauges and meters display too little information, take too much space and carry distracting decoration. His bullet graph shows qualitative ranges as intensities of **one hue**, which keeps colour minimal and works for colourblind readers. Bullet graphs are not for flow, part-to-whole or distribution. — [Wikipedia: Bullet graph](https://en.wikipedia.org/wiki/Bullet_graph); [Few, Why Most Dashboards Fail](https://blogs.ischool.berkeley.edu/i247s13/files/2013/02/WhyMostDashboardsFail.pdf); [Tableau](https://www.tableau.com/en-gb/chart/what-is-bullet-graph)
- Nussbaumer Knaflic: pre-attentive attributes (colour, size, position on the page) direct attention. Her test: look away, look back, and note where your eyes land first. — [Tableau blog excerpt, "Where are your eyes drawn?"](https://www.tableau.com/de-de/blog/where-are-your-eyes-drawn-45392)
- An empirical study co-authored by Knaflic found "neither decluttering alone nor the addition of focusing showed strong evidence for improving trustworthiness". Decluttering is about clarity, not credibility. — [Ajani et al., par.nsf.gov](https://par.nsf.gov/servlets/purl/10350268)
- Cairo's five qualities: truthful (first), functional, beautiful (elegant, no chartjunk), insightful (reveals evidence that would otherwise be hard to see), enlightening. Each is a matter of degree. — [Cornell INFO3312 notes](https://info3312.infosci.cornell.edu/notes/great-viz.html); [Data School summary](https://thedataschool.co.uk/laura-brylka/the-five-qualities-of-great-vizualizations-according-to-alberto-cairo)

### Inferences
- **Traffic-light scorecards:** red/green is the commonest colourblind confusion, and three-colour status hides magnitude. Following Few's one-hue principle, use grey for OK, one accent for the problem, and a short text label or sparkline. (No direct Few quote on RAG found; this is inferred from the bullet-graph rationale.)
- **Annotated "anatomy" diagram** (a cutaway with callouts, as in a news explainer): best for "here is the system, here is what is wrong", with numbered callouts in reading order and everything else muted. No primary source fetched; it is standard practice in news graphics (Cairo's *Functional Art* domain).
- Recipe for a simple situation diagram: (1) choose the form by the question (duplication → matrix; parallel paths → sankey or metro; failing step → journey map or swimlane; variants → small multiples). (2) Grey everything. (3) Put one accent colour on the problem. (4) Add a direct-label annotation stating the takeaway as a sentence. (5) Run the eyes-drawn test.

### Gaps
- Could not fetch the Storytelling with Data blog post on pre-attentive attributes (404). The Tableau excerpt was used instead.
- No direct primary-source statement from Few on red/amber/green indicators was found.
