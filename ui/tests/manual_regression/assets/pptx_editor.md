test 1: A presentation edited and commented on in the editor opens cleanly in Microsoft PowerPoint
(manual only: the automated counterpart is tests/playwright/pptx-editor.spec.ts, which cannot drive PowerPoint itself)
- [setup] copy a PowerPoint presentation with a chart, speaker notes and at least one comment into a project's docs folder
- [browser] open the file in Flowpad; validate the comment shows in the Comments panel under its slide, and "Has charts" shows next to Save
- [browser] change a word on a slide and in its notes; comment on a selected word; reply to the first comment; resolve it; press Save
- [desktop] open the same file in Microsoft PowerPoint; validate there is NO repair prompt and the chart is as it was
- [desktop] validate both comments are on their slides, the reply is under its comment, and the first one is resolved
- [desktop] change a word in PowerPoint and save; validate Flowpad shows the change without a reload
