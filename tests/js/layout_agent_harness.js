// Chạy layout_source.SOURCE trên bộ nhớ giả dựng từ một cảnh; agent phải trả lại đúng cảnh đó.
'use strict';
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const { digest, profile, members, scene } = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const BASE = 0x400000, GAME = 0x4000000, TOP = 0x4100000;
const STACK = 0x3000000;
let mem, hook, panel, roll, timers, detached, next;
class P {
  constructor(a) { this.a = Number(a); }
  toString() { return '0x' + this.a.toString(16); }
  equals(o) { return o.a === this.a; }
  isNull() { return this.a === 0; }
  add(n) { return new P(this.a + Number(n)); }
  sub(n) { return new P(this.a - (n instanceof P ? n.a : Number(n))); }
  get() {
    if (!mem.has(this.a)) throw new Error('unmapped ' + this);
    return mem.get(this.a);
  }
  readPointer() { return new P(this.get()); }
  readFloat() { return Math.fround(this.get()); }
}
P.prototype.readUtf16String = function (n) { return this.get().slice(0, n); };
for (const name of ['readS32', 'readU32', 'readU8', 'readUtf8String'])
  P.prototype[name] = function () { return this.get(); };
global.Process = { id: 1, arch: 'ia32', enumerateModules: () => [{ base: new P(BASE), path: 'xajh.exe' }] };
global.Interceptor = { attach: (at, cb) => {
  if (at.a === BASE + profile.roll) { roll = cb; return { detach() { roll = null; detached++; } }; }
  // Hàm: điểm dò giữa hàm (vẽ bảng thuộc tính). Đối tượng: đầu hàm Render.
  if (typeof cb === 'function') { panel = cb; return { detach() { panel = null; detached++; } }; }
  hook = cb;
  return { detach() { hook = null; detached++; } };
} };
global.setTimeout = (fn, ms) => { const t = { fn, ms, on: true }; timers.push(t); return t; };
global.clearTimeout = t => { t.on = false; };
const fire = ms => timers.filter(t => t.on && t.ms === ms).forEach(t => { t.on = false; t.fn(); });
const alloc = n => (next += n) - n;
function set(base, values) { for (const [off, v] of Object.entries(values)) mem.set(base + Number(off), v); }
function name(value) { const p = alloc(256); mem.set(p, value); return p; }
// Danh sách nối theo đúng thứ tự `values`; trả về nút đầu.
function chain(values, nextOff, valueOff) {
  let head = 0;
  for (const v of [...values].reverse()) { const n = alloc(16); set(n, { [nextOff]: head, [valueOff]: v }); head = n; }
  return head;
}
function control(c, dlg) {
  const p = Number(c.id), [x, y, w, h] = c.rect, [bx, by, bw, bh] = c.base;
  set(p, { 0x10: c.mine ? dlg : 1, 0x18: name(c.name), 0x78: +c.shown, 0x7b: +c.through, 0x84: x, 0x88: y, 0x8c: w,
    0x90: h, 0x94: bx, 0x98: by, 0x9c: bw, 0xa0: bh });
  if (c.words) {
    const text = alloc(256) + 32;
    set(text, { [-8]: c.words.length, 0: c.words });
    set(p, { 0xb8: text });
  }
  if (c.material) {
    const text = alloc(64) + 32;
    set(text, { [-8]: c.material.text.length, 0: c.material.text });
    set(p, { 0xb8: text, 0x12c: c.material.item, 0x138: c.material.need });
  }
  return p;
}
function dialog(d, manager) {
  const p = Number(d.id);
  let host = 0;
  if (d.parent) { host = alloc(0x200); set(host, { 0x10: Number(d.parent), 0x84: d.host[0], 0x88: d.host[1] }); }
  set(p, { 0: BASE + (profile.classes[d.kind] ? profile.classes[d.kind][0] : 0x999000), 0x10: +d.hit, 0x34: d.owner ? manager : 1,
    0x38: host, 0x4c: name(d.name), 0x80: d.layer ? 1 : 0, 0x94: 1, 0x98: d.scale, 0x9c: d.pos[0], 0xa0: d.pos[1],
    0xa4: d.size[0], 0xa8: d.size[1], 0xac: d.base[0], 0xb0: d.base[1], 0x1c4: d.image ? 1 : 0,
    0x24c: chain(d.controls.map(c => control(c, p)).reverse(), 8, 4) });
  if (d.kind === 'drag') {
    const from = d.held && scene.dialogs.find(o => o.name === d.held.dialog).controls.find(c => c.name === d.held.control);
    set(p, { 0x28c: from ? Number(from.id) : 0, 0x288: d.held ? d.held.pack : 0 });
    if (from) mem.set(Number(from.id) + 0x12c, d.held.slot);
  }
  if (d.used) set(p, { 0x294: Number(d.controls.find(c => c.name === 'Txt_BagNum').id) });
  if (d.ask) set(p, { 0x168: d.ask.slot, 0x16c: d.ask.pack });
  for (const [n, off] of Object.entries(members[d.kind] || {})) mem.set(p + off, Number(d.members[n]));
  return p;
}
function manager(p, kind, dialogs) {
  const half = Math.ceil(dialogs.length / 2), made = dialogs.map(d => dialog(d, p)), [l, t, r, b] = scene.viewport;
  set(p, { 0: BASE + profile.classes[kind][0], 0x1c: 1, 0x2fc: 1, 0x304: l, 0x308: t, 0x30c: r, 0x310: b, 0x7c: 0, 0x2c4: 0,
    0x90: chain(made.slice(0, half), 0, 8), 0xb0: chain(made.slice(half), 0, 8) });
}
function setup() {
  mem = new Map(); hook = null; panel = null; roll = null; timers = []; detached = 0; next = 0x8000000;
  const render = BASE + profile.render;
  profile.bytes.match(/../g).forEach((h, i) => mem.set(render + i, parseInt(h, 16)));
  profile.panel_bytes.match(/../g).forEach((h, i) => mem.set(BASE + profile.panel + i, parseInt(h, 16)));
  profile.roll_bytes.match(/../g).forEach((h, i) => mem.set(BASE + profile.roll + i, parseInt(h, 16)));
  mem.set(BASE + profile.classes.base[0] + 0x24, render);
  for (const [rva, rtti] of Object.values(profile.classes)) {
    const col = alloc(32), type = alloc(128);
    mem.set(BASE + rva - 4, col); mem.set(col + 12, type); mem.set(type + 8, rtti);
  }
  manager(TOP, 'top', scene.dialogs.slice(0, 1));
  manager(GAME, 'game', scene.dialogs.slice(1));
}
function drawPanels() {
  for (const p of scene.panels) {
    const dlg = alloc(0x400), owner = alloc(0x200), ctl = alloc(0x200), body = alloc(0x200), list = alloc(128);
    const str = value => { const at = alloc(64) + 32; set(at, { [-8]: value.length, 0: value }); return at; };
    set(owner, { 0x4c: name(p.dialog) }); set(ctl, { 0x10: owner, 0x18: name(p.control) });
    mem.set(GAME + 0x2c4, p.control ? ctl : 0);
    const texts = new Map(p.parts), [x, y, w, h] = p.rect;
    for (let i = 0; i < 30; i++) mem.set(list + 4 * i, str(texts.get(i) || ''));
    set(body, { 0x78: 1, 0x84: p.body[0], 0x88: p.body[1], 0x8c: p.body[2], 0x90: p.body[3] });
    set(dlg, { 0: BASE + profile.classes.hint[0], 0x34: GAME, 0x4c: name(p.board), 0x94: 1, 0x9c: x, 0xa0: y, 0xa4: w, 0xa8: h,
      0x2d8: body, 0x390: list, 0x39c: 30, 0x3da: 1 });
    if (tamper) tamper(dlg);
    if (panel) panel.call({ context: { ecx: new P(dlg) } });
  }
}
let tamper = null;
const draw = (...managers) => managers.forEach(m => {
  if (hook) hook.onEnter.call({ context: { ecx: new P(m) } });
  if (m === GAME) drawPanels();  // Game vẽ bảng thuộc tính ở cuối Render của chính manager đó.
});
function boot() { setup(); global.rpc = { exports: null }; eval(src); return rpc.exports; }
function refused(change) {
  const api = boot();
  change();
  try { api.start(digest); return 'started'; } catch (e) { return e.message; }
}
async function shot(change, ...managers) {
  const api = boot();
  api.start(digest);
  change(api);
  const wait = api.snapshot(1000);
  draw(...managers);
  fire(1000);
  const data = await wait;
  return { data, hooked: api.hooked() };
}
(async () => {
  const out = {};
  out.scene = await shot(() => {}, GAME, TOP);
  // Khung hình bắt đầu giữa chừng: chờ đủ một lượt game rồi top.
  out.midframe = await shot(() => {}, TOP, GAME, TOP);
  const last = Number(scene.dialogs[scene.dialogs.length - 1].id);
  out.hidden = await shot(() => mem.set(last + 0x94, 0), GAME, TOP);
  out.unreadable = await shot(() => mem.delete(last + 0x9c), GAME, TOP);
  const item = scene.dialogs.find(d => d.kind === 'artifact').controls.find(c => c.name === 'Img_Item');
  out.badMaterial = await shot(() => mem.set(mem.get(Number(item.id) + 0xb8) - 8, 99999), GAME, TOP);
  const bag = Number(scene.dialogs.find(d => d.used).id);
  out.otherLabel = await shot(() => mem.set(bag + 0x294, 0x777), GAME, TOP);
  const drag = Number(scene.dialogs.find(d => d.kind === 'drag').id);
  out.dragEmpty = await shot(() => mem.set(drag + 0x28c, 0), GAME, TOP);
  out.dragBad = await shot(() => mem.set(drag + 0x28c, 0x777), GAME, TOP);
  const ask = Number(scene.dialogs.find(d => d.ask).id);
  out.askBad = await shot(() => mem.delete(ask + 0x16c), GAME, TOP);
  out.badName = await shot(() => mem.delete(mem.get(last + 0x4c)), GAME, TOP);
  out.loop = await shot(() => { const n = mem.get(GAME + 0x90); mem.set(n, n); }, GAME, TOP);
  out.badPanel = await shot(() => { tamper = dlg => mem.set(dlg + 0x39c, 99); }, GAME, TOP);
  out.unbuilt = await shot(() => { tamper = dlg => mem.set(dlg + 0x3da, 0); }, GAME, TOP);
  out.otherClass = await shot(() => { tamper = dlg => mem.set(dlg, BASE + profile.classes.bag[0]); }, GAME, TOP);
  tamper = null;
  out.idle = await shot(() => {});
  out.noGame = await shot(() => {}, TOP, TOP);
  {
    // Vẽ được nửa khung hình rồi mới khựng: vẫn là khựng, không phải 'không ở màn chơi'.
    const now = Date.now;
    const api = boot(); api.start(digest);
    const wait = api.snapshot(1000);
    draw(TOP);
    Date.now = () => now() + 1000;
    fire(1000);
    out.stalledLate = await wait;
    Date.now = now;
  }
  out.wrongBytes = refused(() => mem.set(BASE + profile.render + 5, 0x90));
  out.wrongPanel = refused(() => mem.set(BASE + profile.panel + 2, 0x90));
  out.wrongSlot = refused(() => mem.set(BASE + profile.classes.base[0] + 0x24, 1));
  out.wrongClass = refused(() => mem.set(mem.get(mem.get(BASE + profile.classes.bag[0] - 4) + 12) + 8, '.?AVKhac@@'));
  out.lazy = (() => { const api = boot(); api.start(digest); return api.hooked(); })();
  {
    const api = boot();
    api.start(digest);
    let wait = api.snapshot(1000); draw(GAME, TOP); await wait;
    const during = api.hooked();
    fire(5000);
    const idle = api.hooked();
    wait = api.snapshot(1000); draw(GAME, TOP);
    const again = !(await wait).error;
    wait = api.snapshot(1000);
    api.stop();
    out.lifecycle = { during, idle, again, stopped: (await wait).error, hooked: api.hooked(), detached };
  }
  {
    // Bộ đếm yêu cầu tẩy: gắn ở lần hỏi đầu, sống qua lúc bộ chụp tự gỡ, dừng rồi gắn lại thì đổi số lần gắn.
    const api = boot();
    api.start(digest);
    const first = api.rolls();
    roll(); roll();
    const wait = api.snapshot(1000); draw(GAME, TOP); await wait;
    fire(5000);
    roll();
    const second = api.rolls();
    api.stop();
    const left = [roll === null, api.hooked()];
    out.rolls = { first, second, left, again: api.rolls() };
    const other = boot(); other.start(digest);
    mem.set(BASE + profile.roll + 3, 0x90);
    try { other.rolls(); out.badRoll = 'đếm'; } catch (e) { out.badRoll = [e.message, roll === null]; }
  }
  try { const api = boot(); api.start('khác'); out.unknown = 'started'; } catch (e) { out.unknown = e.message; }
  console.log(JSON.stringify(out));
})();
