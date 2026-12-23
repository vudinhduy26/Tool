// Chạy probe_quantity.SOURCE trên bộ nhớ giả. Mọi địa chỉ được đọc đều ghi lại để chứng minh chặn TRƯỚC khi đọc chữ.
'use strict';
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const { digest, profile, layout } = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const BASE = 0x400000, QSHOP = 0xe86fac;
const QTY = 0x5000000, POPUP = 0x5100000, SHOP = 0x5200000, BACK = 0x5300000, MANAGER = 0x5400000, TEXT = 0x5500000;
let mem, reads, hook;
class P {
  constructor(a) { this.a = Number(a); }
  toString() { return '0x' + this.a.toString(16); }
  equals(o) { return o.a === this.a; }
  add(n) { return new P(this.a + Number(n)); }
  sub(n) { return new P(this.a - Number(n)); }
  get() {
    reads.push(this.a);
    if (!mem.has(this.a)) throw new Error('unmapped ' + this);
    return mem.get(this.a);
  }
  readPointer() { return new P(this.get()); }
  readFloat() { return Math.fround(this.get()); }
}
for (const name of ['readS32', 'readU32', 'readU16', 'readU8', 'readUtf16String', 'readUtf8String'])
  P.prototype[name] = function () { return this.get(); };
global.Process = { id: 1, arch: 'ia32', enumerateModules: () => [{ base: new P(BASE), path: 'xajh.exe' }] };
global.Interceptor = { attach: (_, cb) => { hook = cb; return { detach() { hook = null; } }; } };
global.setTimeout = () => 1;
global.clearTimeout = () => {};
function set(base, values) { for (const [off, v] of Object.entries(values)) mem.set(base + Number(off), v); }
function control(box, dlg, rect, scale, text) {
  const buf = TEXT + (box - QTY) / 16;
  const [x, y, w, h] = rect;
  set(box, { 0: BASE + profile.edit, 0x10: dlg, 0x78: 1, 0x94: x, 0x98: y, 0x9c: w, 0xa0: h, 0xb8: buf,
    0x84: Math.trunc(x * scale), 0x88: Math.trunc(y * scale), 0x8c: Math.trunc(w * scale), 0x90: Math.trunc(h * scale) });
  set(buf, { '-8': text.length, 0: text, [text.length * 2]: text.length ? 0 : '' });
}
function dialog(dlg, rva, size, pos, scale) {
  set(dlg, { 0: BASE + rva, 0x34: MANAGER, 0x94: 1, 0x98: 1, 0x9c: pos[0], 0xa0: pos[1], 0xac: size[0], 0xb0: size[1],
    0xa4: Math.trunc(size[0] * scale + 0.5), 0xa8: Math.trunc(size[1] * scale + 0.5), 0x15c: 0 });
}
function setup(scale = 0.75, rtti = '.?AVCDlgQshopCheckSingle@@') {
  mem = new Map(); reads = []; hook = null;
  const render = BASE + profile.render, col = 0x5600000, type = 0x5610000;
  set(render, { 0: 0xa164, 0x15: 0x5624ec83, 0x1c: 0xe8, 0x1d: profile.call });
  mem.set(BASE + profile.edit + 32, render);
  mem.set(BASE + profile.popup - 4, col); mem.set(col + 12, type); mem.set(type + 8, rtti);
  set(MANAGER, { 0x2fc: scale, 0x304: 0, 0x308: 0 });
  // Tấm nền Control_Edt_BackMain của QShop: gốc (0,0), trống, đúng như lượt 10:33.
  dialog(SHOP, QSHOP, [836, 576], [0, 0], scale);
  control(BACK, SHOP, [0, 0, 836, 576], scale, '');
  set(SHOP, { 0x294: BACK });  // Tình huống xấu nhất: cùng offset cũng trỏ lại ô.
  dialog(POPUP, profile.popup, layout.dialog, [396, 224], scale);
  control(QTY, POPUP, layout.edit, scale, '');
  text(QTY, '10');
  set(POPUP, { 0x294: QTY, 0x15c: QTY });
}
function text(box, value) {
  const buf = mem.get(box + 0xb8);
  mem.set(buf - 8, value.length); mem.set(buf + value.length * 2, 0); mem.set(buf, value.length ? value : 0);
}
const draw = (...boxes) => boxes.forEach(b => hook && hook.onEnter.call({ context: { ecx: new P(b) } }));
// Địa chỉ con trỏ chữ và bộ đệm chữ của mọi ô.
const contentReads = () => reads.filter(a => [QTY, BACK].some(b => a === b + 0xb8) || (a >= TEXT - 8 && a < 0x5600000)).length;
function boot(...args) { setup(...args); eval(src); rpc.exports.start(digest); reads = []; return rpc.exports; }
const out = {};
function scenario(name, change, boxes = [BACK, QTY], scale = 0.75) {
  const api = boot(scale);
  change();
  draw(...boxes); draw(...boxes);
  const first = api.take();
  const armed = api.arm(first.spot ? first.spot.id : 'none');
  draw(...boxes);
  out[name] = { first, armed, after: api.take(), contentReads: contentReads() };
}
global.rpc = { exports: null };
scenario('qshopOnly', () => {}, [BACK]);
scenario('hidden', () => mem.set(POPUP + 0x94, 0));
scenario('controlHidden', () => mem.set(QTY + 0x78, 0));
scenario('wrongMember', () => mem.set(POPUP + 0x294, BACK));
scenario('wrongLayout', () => mem.set(QTY + 0x94, 0));
scenario('wrongDialogSize', () => mem.set(POPUP + 0xac, 836));
scenario('wrongScale', () => mem.set(QTY + 0x84, 5));
const second = 0x5700000, secondBox = 0x5800000;
scenario('twoPopups', () => {
  dialog(second, profile.popup, layout.dialog, [10, 10], 0.75);
  control(secondBox, second, layout.edit, 0.75, '');
  set(second, { 0x294: secondBox });
}, [QTY, secondBox]);
for (const s of [0.75, 1, 1.25, 1.5]) scenario('scale' + s, () => {}, [BACK, QTY], s);
// Trước khi duyệt không đọc chữ; sau khi duyệt chỉ đọc ô SL.
{
  const api = boot();
  draw(BACK, QTY, BACK, QTY);
  const before = contentReads(), spot = api.take().spot;
  const wrong = api.arm('khác');
  draw(BACK, QTY);
  const afterWrong = contentReads();
  api.arm(spot.id);
  const texts = [];
  for (const value of ['', '10', '100', '1001', '7']) { text(QTY, value); draw(BACK, QTY); texts.push(api.take().samples.map(r => r.text)); }
  const back = reads.filter(a => a === BACK + 0xb8).length;
  const n = contentReads();
  mem.set(POPUP + 0x9c, 500); draw(QTY); draw(QTY);
  out.armedFlow = { before, wrong, afterWrong, texts, back, moved: api.take(), readsAfterMove: contentReads() - n };
}
{
  const api = boot();
  draw(QTY); api.arm(api.take().spot.id);
  mem.set(POPUP + 0x94, 0);
  draw(QTY);
  out.closed = { after: api.take(), contentReads: contentReads() };
}
{
  const api = boot();
  api.stop();
  api.start(digest, ['', '10']);
  draw(QTY); api.arm(api.take().spot.id);
  out.limited = ['10', '7'].map(value => { text(QTY, value); draw(QTY); return api.take().samples.map(r => r.text); });
}
try { boot(0.75, '.?AVCDlgQShop@@'); out.rtti = 'started'; } catch (e) { out.rtti = e.message; }
console.log(JSON.stringify(out));
