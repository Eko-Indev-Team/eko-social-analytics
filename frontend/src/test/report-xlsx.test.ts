/**
 * P2-3 (AC-P2-3c): the Excel export opens as a valid workbook and holds exactly the CSV's cells.
 * The zip is read back here independently (local headers, CRC-32 checked against Node's zlib), then sheet1.xml is
 * parsed and every cell is compared with the CSV row it came from.
 */
import { crc32 as nodeCrc32 } from 'node:zlib';
import { reportCsvRows, toCsv } from '@/features/reports/reportCsv';
import { crc32, toXlsx } from '@/features/reports/reportXlsx';
import { reportService } from '@/services/reports';

function unzip(bytes: Uint8Array): Map<string, string> {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const files = new Map<string, string>();
  let at = 0;
  while (view.getUint32(at, true) === 0x04034b50) {
    expect(view.getUint16(at + 8, true)).toBe(0); // stored
    const crc = view.getUint32(at + 14, true);
    const size = view.getUint32(at + 18, true);
    const nameLength = view.getUint16(at + 26, true);
    const extra = view.getUint16(at + 28, true);
    const name = new TextDecoder().decode(bytes.subarray(at + 30, at + 30 + nameLength));
    const data = bytes.subarray(at + 30 + nameLength + extra, at + 30 + nameLength + extra + size);
    expect(nodeCrc32(Buffer.from(data))).toBe(crc);
    files.set(name, new TextDecoder().decode(data));
    at += 30 + nameLength + extra + size;
  }
  expect(view.getUint32(at, true)).toBe(0x02014b50); // central directory follows
  return files;
}

const colIndex = (ref: string) => [...ref.replace(/\d+$/, '')].reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0) - 1;

describe('Excel export (P2-3)', () => {
  it('CRC-32 matches Node zlib', () => {
    const sample = new TextEncoder().encode('NADIA report ✓ ₹ हिंदी');
    expect(crc32(sample)).toBe(nodeCrc32(Buffer.from(sample)));
  });

  it('a report workbook opens and every cell equals the CSV cell', async () => {
    const detail = await reportService.get('rep-2024-884');
    const rows = reportCsvRows(detail);
    const files = unzip(toXlsx(rows, detail.report.title));
    expect([...files.keys()]).toEqual(['[Content_Types].xml', '_rels/.rels', 'xl/workbook.xml', 'xl/_rels/workbook.xml.rels', 'xl/worksheets/sheet1.xml']);

    const doc = new DOMParser().parseFromString(files.get('xl/worksheets/sheet1.xml')!, 'application/xml');
    expect(doc.getElementsByTagName('parsererror')).toHaveLength(0);
    const sheet: string[][] = [];
    for (const row of Array.from(doc.getElementsByTagName('row'))) {
      const r = Number(row.getAttribute('r')) - 1;
      sheet[r] = [];
      for (const c of Array.from(row.getElementsByTagName('c'))) {
        const text = c.getAttribute('t') === 'inlineStr' ? c.getElementsByTagName('t')[0].textContent : c.getElementsByTagName('v')[0].textContent;
        sheet[r][colIndex(c.getAttribute('r')!)] = text ?? '';
      }
    }
    const asText = (v: unknown) => (v === null || v === undefined ? '' : String(v));
    rows.forEach((row, r) => row.forEach((v, c) => expect(sheet[r]?.[c] ?? '', `row ${r + 1} col ${c + 1}`).toBe(asText(v))));
    expect(sheet.length).toBe(rows.length);
    // The same cells give the same CSV text.
    expect(toCsv(sheet.map((row) => Array.from(row, (v) => v ?? '')))).toBe(toCsv(rows.map((row) => row.map(asText))));
  });

  it('escapes markup and drops control characters', () => {
    const files = unzip(toXlsx([['<b>&"x"\u0001', 42, '4.25', null]]));
    const xml = files.get('xl/worksheets/sheet1.xml')!;
    expect(xml).toContain('&lt;b&gt;&amp;&quot;x&quot;</t>');
    expect(xml).toContain('<c r="B1"><v>42</v></c><c r="C1"><v>4.25</v></c></row>');
  });
});
