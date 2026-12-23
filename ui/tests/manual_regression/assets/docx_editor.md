test 1: A document commented on in the editor opens cleanly in Microsoft Word
(manual only: the automated counterpart is tests/playwright/docx-editor.spec.ts, which cannot drive Word itself)
- [setup] copy a Word document with a table and at least one comment into a project's docs folder
- [browser] open the file in Flowpad; validate the comment shows in the Comments panel and its text is highlighted on the page
- [browser] select text in a table cell and comment on it; reply to the first comment; resolve it; press Save
- [desktop] open the same file in Microsoft Word; validate there is NO repair prompt
- [desktop] validate both comments sit on the right text, the reply is under its comment, and the first one is resolved
- [desktop] change a word in Word and save; validate Flowpad shows the change without a reload
