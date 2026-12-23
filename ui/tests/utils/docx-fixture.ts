import JSZip from 'jszip';

const NS =
  'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml"';
const REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const CT = 'application/vnd.openxmlformats-officedocument.wordprocessingml';
const PAGE =
  '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="708" w:footer="708" w:gutter="0"/></w:sectPr>';

const run = (text: string) => `<w:r><w:t xml:space="preserve">${text}</w:t></w:r>`;

/** Three paragraphs: a comment with a reply on "within ten days", a tracked change, plain text. */
export const REVIEWED_BODY =
  `<w:p>${run('The supplier delivers ')}<w:commentRangeStart w:id="0"/><w:commentRangeStart w:id="1"/>${run('within ten days')}` +
  '<w:commentRangeEnd w:id="0"/><w:r><w:commentReference w:id="0"/></w:r><w:commentRangeEnd w:id="1"/><w:r><w:commentReference w:id="1"/></w:r>' +
  `${run(' of the order.')}</w:p>` +
  `<w:p>${run('Payment is due ')}<w:del w:id="90" w:author="Dana"><w:r><w:delText>monthly</w:delText></w:r></w:del><w:ins w:id="91" w:author="Dana">${run('weekly')}</w:ins>${run('.')}</w:p>` +
  `<w:p>${run('Closing paragraph without comments.')}</w:p>`;

const comment = (id: number, author: string, text: string, paraId: string) =>
  `<w:comment w:id="${id}" w:author="${author}" w:date="2026-12-01T10:00:00Z"><w:p w14:paraId="${paraId}">${run(text)}</w:p></w:comment>`;

/** A minimal .docx with this body, and the comments of `REVIEWED_BODY` when asked for. */
export async function makeDocx(body: string, { comments = false } = {}): Promise<Uint8Array> {
  const zip = new JSZip();
  const extra = comments
    ? `<Override PartName="/word/comments.xml" ContentType="${CT}.comments+xml"/><Override PartName="/word/commentsExtended.xml" ContentType="${CT}.commentsExtended+xml"/>`
    : '';
  zip.file(
    '[Content_Types].xml',
    `<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="${CT}.document.main+xml"/>${extra}</Types>`,
  );
  const rels = (inner: string) =>
    `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">${inner}</Relationships>`;
  zip.file('_rels/.rels', rels(`<Relationship Id="rId1" Type="${REL}/officeDocument" Target="word/document.xml"/>`));
  zip.file(
    'word/_rels/document.xml.rels',
    rels(
      comments
        ? `<Relationship Id="rId1" Type="${REL}/comments" Target="comments.xml"/><Relationship Id="rId2" Type="http://schemas.microsoft.com/office/2011/relationships/commentsExtended" Target="commentsExtended.xml"/>`
        : '',
    ),
  );
  zip.file('word/document.xml', `<w:document ${NS}><w:body>${body}${PAGE}</w:body></w:document>`);
  if (comments) {
    zip.file(
      'word/comments.xml',
      `<w:comments ${NS}>${comment(0, 'Dana', 'Can we make it seven?', '20000001')}${comment(1, 'Omer', 'Seven works.', '20000002')}</w:comments>`,
    );
    zip.file(
      'word/commentsExtended.xml',
      `<w15:commentsEx ${NS}><w15:commentEx w15:paraId="20000001" w15:done="0"/><w15:commentEx w15:paraId="20000002" w15:paraIdParent="20000001" w15:done="0"/></w15:commentsEx>`,
    );
  }
  return zip.generateAsync({ type: 'uint8array' });
}

export async function readPart(bytes: Uint8Array, path: string): Promise<string> {
  return (await (await JSZip.loadAsync(bytes)).file(path)?.async('string')) ?? '';
}
