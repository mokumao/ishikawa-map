'use strict';
// 非公開試験用。入力は標準入力のPNGのみ。言語データはnpmで準備したものに限定。
const { createWorker, OEM, PSM } = require('tesseract.js');
const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline');

async function openWorker(code, pageMode) {
  const model = code === 'jpn' ? require('@tesseract.js-data/jpn') : require('@tesseract.js-data/eng');
  const langPath = path.resolve(model.langPath, '..', '4.0.0_best_int');
  fs.accessSync(path.join(langPath, code + '.traineddata.gz'), fs.constants.R_OK);
  const worker = await createWorker(code, OEM.LSTM_ONLY, { langPath, cacheMethod: 'none' });
  await worker.setParameters({ tessedit_pageseg_mode: pageMode ? PSM.AUTO : PSM.SINGLE_LINE });
  return worker;
}

async function main() {
  const mode = process.argv[2];
  if (!['pages', 'cells'].includes(mode)) throw new Error();
  const input = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  const workers = new Map();
  let index = 0;
  try {
    for await (const line of input) {
      if (++index > (mode === 'pages' ? 3 : 64) || line.length > 32 * 1024 * 1024) throw new Error();
      const { code, png } = JSON.parse(line);
      if (code !== 'jpn' && !(mode === 'cells' && code === 'eng')) throw new Error();
      const buf = Buffer.from(png, 'base64');
      const max = mode === 'pages' ? 3800 : 1800;
      if (buf.subarray(0, 8).toString('hex') !== '89504e470d0a1a0a'
          || buf.readUInt32BE(16) > max || buf.readUInt32BE(20) > max) throw new Error();
      if (!workers.has(code)) workers.set(code, await openWorker(code, mode === 'pages'));
      const { data } = await workers.get(code).recognize(buf, {}, { blocks: true, text: true });
      const lines = [];
      for (const block of data.blocks || []) {
        for (const para of block.paragraphs) {
          for (const { text, bbox } of para.lines) {
            if (text.trim()) lines.push({
              text: text.trim(), x: bbox.x0, y: bbox.y0, right: bbox.x1, bottom: bbox.y1,
            });
          }
        }
      }
      process.stdout.write(JSON.stringify({ index, lines }) + '\n');
    }
  } finally {
    await Promise.all(Array.from(workers.values(), worker => worker.terminate()));
  }
}

main().catch(() => {
  process.stderr.write('OCR failed\n');
  process.exit(1);
});
