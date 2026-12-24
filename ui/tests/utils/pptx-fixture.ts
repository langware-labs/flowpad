import { HAS_RTL } from '../../src/lib/rtl';
import JSZip from 'jszip';

const NS =
  'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"';
const REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const CT = 'application/vnd.openxmlformats-officedocument.presentationml';
const HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n';
const GROUP =
  '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>';
const CLR_MAP =
  '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>';

const color = (name: string, hex: string) => `<a:${name}><a:srgbClr val="${hex}"/></a:${name}>`;
const FONT = '<a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface="Arial"/>';
const FILL = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>';
const LINE = `<a:ln w="9525">${FILL}</a:ln>`;
const EFFECT = '<a:effectStyle><a:effectLst/></a:effectStyle>';
const THEME =
  `<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Plain"><a:themeElements><a:clrScheme name="Plain">` +
  color('dk1', '000000') +
  color('lt1', 'FFFFFF') +
  color('dk2', '1F2937') +
  color('lt2', 'F3F4F6') +
  ['4472C4', 'ED7D31', 'A5A5A5', 'FFC000', '5B9BD5', '70AD47'].map((hex, i) => color(`accent${i + 1}`, hex)).join('') +
  color('hlink', '0563C1') +
  color('folHlink', '954F72') +
  `</a:clrScheme><a:fontScheme name="Plain"><a:majorFont>${FONT}</a:majorFont><a:minorFont>${FONT}</a:minorFont></a:fontScheme>` +
  `<a:fmtScheme name="Plain"><a:fillStyleLst>${FILL.repeat(3)}</a:fillStyleLst><a:lnStyleLst>${LINE.repeat(3)}</a:lnStyleLst><a:effectStyleLst>${EFFECT.repeat(3)}</a:effectStyleLst><a:bgFillStyleLst>${FILL.repeat(3)}</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>`;

const isRtl = (text: string) => HAS_RTL.test(text);
const textBox = (id: number, y: number, text: string) =>
  `<p:sp><p:nvSpPr><p:cNvPr id="${id}" name="Text ${id}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>` +
  `<p:spPr><a:xfrm><a:off x="838200" y="${y}"/><a:ext cx="10515600" cy="900000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>` +
  `<p:txBody><a:bodyPr wrap="square"/><a:lstStyle/><a:p><a:pPr${isRtl(text) ? ' algn="r" rtl="1"' : ''}/><a:r><a:rPr lang="${isRtl(text) ? 'he-IL' : 'en-US'}" sz="3200"/><a:t>${text}</a:t></a:r></a:p></p:txBody></p:sp>`;

const NOTES_BODY =
  '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="body" sz="quarter" idx="1"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="685800" y="4343400"/><a:ext cx="5486400" cy="4114800"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-US"/><a:t>Notes</a:t></a:r></a:p></p:txBody></p:sp>';

const tree = (inner: string) => `<p:cSld><p:spTree>${GROUP}${inner}</p:spTree></p:cSld>`;

/**
 * A small .pptx: one slide for each list of texts, every text in a box of its own (ids from 2).
 * Without a notes master it is as PowerPoint makes a deck whose notes were never used.
 */
export async function makePptx(
  slides: readonly (readonly string[])[],
  { notesMaster = true } = {},
): Promise<Uint8Array> {
  const zip = new JSZip();
  const add = (path: string, xml: string) => zip.file(path, HEAD + xml);
  const rels = (path: string, targets: readonly [type: string, target: string][]) =>
    add(
      path,
      `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">${targets
        .map(([type, target], i) => `<Relationship Id="rId${i + 1}" Type="${REL}/${type}" Target="${target}"/>`)
        .join('')}</Relationships>`,
    );
  const part = (name: string, type: string) =>
    `<Override PartName="/ppt/${name}.xml" ContentType="${CT}.${type}+xml"/>`;
  add(
    '[Content_Types].xml',
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>' +
      part('presentation', 'presentation.main') +
      part('slideMasters/slideMaster1', 'slideMaster') +
      part('slideLayouts/slideLayout1', 'slideLayout') +
      '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>' +
      slides.map((_, i) => part(`slides/slide${i + 1}`, 'slide')).join('') +
      (notesMaster
        ? `${part('notesMasters/notesMaster1', 'notesMaster')}<Override PartName="/ppt/theme/theme2.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>`
        : '') +
      '</Types>',
  );
  rels('_rels/.rels', [['officeDocument', 'ppt/presentation.xml']]);
  add(
    'ppt/presentation.xml',
    `<p:presentation ${NS}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>${notesMaster ? `<p:notesMasterIdLst><p:notesMasterId r:id="rId${slides.length + 3}"/></p:notesMasterIdLst>` : ''}<p:sldIdLst>${slides
      .map((_, i) => `<p:sldId id="${256 + i}" r:id="rId${i + 2}"/>`)
      .join(
        '',
      )}</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>`,
  );
  rels('ppt/_rels/presentation.xml.rels', [
    ['slideMaster', 'slideMasters/slideMaster1.xml'],
    ...slides.map((_, i): [string, string] => ['slide', `slides/slide${i + 1}.xml`]),
    ['theme', 'theme/theme1.xml'],
    ...(notesMaster ? [['notesMaster', 'notesMasters/notesMaster1.xml'] as [string, string]] : []),
  ]);
  if (notesMaster) {
    add('ppt/theme/theme2.xml', THEME);
    add('ppt/notesMasters/notesMaster1.xml', `<p:notesMaster ${NS}>${tree(NOTES_BODY)}${CLR_MAP}</p:notesMaster>`);
    rels('ppt/notesMasters/_rels/notesMaster1.xml.rels', [['theme', '../theme/theme2.xml']]);
  }
  add('ppt/theme/theme1.xml', THEME);
  add(
    'ppt/slideMasters/slideMaster1.xml',
    `<p:sldMaster ${NS}><p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg><p:spTree>${GROUP}</p:spTree></p:cSld>${CLR_MAP}<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>`,
  );
  rels('ppt/slideMasters/_rels/slideMaster1.xml.rels', [
    ['slideLayout', '../slideLayouts/slideLayout1.xml'],
    ['theme', '../theme/theme1.xml'],
  ]);
  add(
    'ppt/slideLayouts/slideLayout1.xml',
    `<p:sldLayout ${NS} type="blank" preserve="1">${tree('').replace('<p:cSld>', '<p:cSld name="Blank">')}<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>`,
  );
  rels('ppt/slideLayouts/_rels/slideLayout1.xml.rels', [['slideMaster', '../slideMasters/slideMaster1.xml']]);
  slides.forEach((texts, i) => {
    const boxes = texts.map((text, n) => textBox(n + 2, 600000 + n * 1200000, text)).join('');
    add(
      `ppt/slides/slide${i + 1}.xml`,
      `<p:sld ${NS}>${tree(boxes)}<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>`,
    );
    rels(`ppt/slides/_rels/slide${i + 1}.xml.rels`, [['slideLayout', '../slideLayouts/slideLayout1.xml']]);
  });
  return zip.generateAsync({ type: 'uint8array' });
}
