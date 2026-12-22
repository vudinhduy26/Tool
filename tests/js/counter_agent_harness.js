// Chạy AGENT_SOURCE (tooltip_text.py) với Frida giả trên Node: tái hiện chỗ gọi DÙNG CHUNG xajh.exe+0x98c55 của game,
// nơi '%d/%d' (Dùng 0/130) xen với '^%02X%02X%02X' (màu ^FFFFFF = 255,255,255) mỗi khung hình (lỗi 13:25 ngày 22/12).
'use strict';
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const mem = {};
class P {
  constructor(a) { this.a = Number(a); }
  toString() { return '0x' + this.a.toString(16); }
  equals(o) { return !!o && o.a === this.a; }
  add(n) { return new P(this.a + Number(n)); }
  sub(o) { return new P(this.a - o.a); }
  isNull() { return this.a === 0; }
  readUtf16String(n) { const s = mem[this.a]; if (typeof s !== 'string') throw new Error('bad'); return s.slice(0, n); }
  readS32() { const v = mem[this.a]; if (typeof v !== 'number') throw new Error('bad'); return v; }
}
let hook = null;
let clock = 1000;
Date.now = () => clock;
global.ptr = (s) => new P(parseInt(s));
global.Process = {
  enumerateModules: () => [{ enumerateRanges: () => [] }],
  findModuleByName: (n) => (n === 'msvcr80.dll' ? { getExportByName: () => new P(0x1000) } : null),
  findModuleByAddress: () => ({ name: 'xajh.exe', base: new P(0x400000) }),
};
global.Memory = { scanSync: () => [] };
global.Interceptor = { attach: (t, cb) => { hook = cb; return { detach() { hook = null; } }; } };
global.rpc = { exports: null };
eval(src);
const ex = rpc.exports;
const SITE = 0x498c55, DV = 0xf27a5e, PAIR = 0x7000, COLOR = 0x7100, NUM = 0x7200;
mem[PAIR] = '%d/%d'; mem[COLOR] = '^%02X%02X%02X'; mem[NUM] = '%d';
let va = 0x9000;
function call(ra, fmt, ...ints) {
  if (!hook) return;
  const base = (va += 0x40);
  ints.forEach((v, i) => { mem[base + 4 * i] = v; });
  hook.onEnter.call({ returnAddress: new P(ra) }, [new P(0x8000), new P(fmt), new P(base)]);
}
function frame(used) {  // Một khung hình như game thật lúc 13:25.
  call(SITE, COLOR, 255, 255, 255);
  call(SITE, PAIR, used, 130);
  call(SITE, COLOR, 255, 255, 255);
  call(SITE, NUM, 90);
  call(SITE, PAIR, 0, 100);  // Giả định xấu: cùng chỗ gọi vẽ thêm '%d/%d' của ô chứa 100.
  call(DV, PAIR, 9, 100);
  call(DV, PAIR, 0, 100);
  clock += 40;
}
const out = {};
ex.counterDiscover(4000);
for (let i = 0; i < 25; i++) frame(0);
out.discover = JSON.parse(JSON.stringify(ex.counterRead(4000).sources)).map(s => ({ addr: s.addr, out: s.out, values: s.values }));
ex.counterWatch('0x498c55', 4000, 130);
for (let i = 0; i < 25; i++) frame(0);
out.watch = JSON.parse(JSON.stringify(ex.counterRead(4000).sources)).map(s => ({ addr: s.addr, out: s.out, recent: s.recent }));
for (let i = 0; i < 5; i++) frame(3);
out.watchChanged = ex.counterRead(4000).sources.map(s => ({ addr: s.addr, out: s.out, recent: Object.keys(s.recent) }));
console.log(JSON.stringify(out));
process.exit(0);
