// Chạy AGENT_SOURCE của virtual_hover.py với user32 giả, mọi phím thật đều đang giữ. In JSON kết quả.
const fs = require('fs');
const vm = require('vm');
let now = 1000;
const hooks = {};
class Ptr {
  constructor(v) { this.v = Number(v); }
  isNull() { return this.v === 0; }
  toInt32() { return this.v | 0; }
  add(n) { return new Ptr(this.v + n); }
  readS32() { return memory[this.v] | 0; }
  readU32() { return memory[this.v] >>> 0; }
  readPointer() { return new Ptr(memory[this.v] || 0); }
  writeS32(x) { memory[this.v] = x; return this; }
}
const memory = {};
let heap = 4096;
const context = {
  ptr: v => new Ptr(v), NULL: new Ptr(0), rpc: {}, console,
  Date: { now: () => now },
  Memory: { alloc: n => { heap += n + 16; return new Ptr(heap); } },
  Process: { pointerSize: 4, getModuleByName: () => ({ getExportByName: name => name }) },
  Module: { getExportByName: (_m, name) => name },
  Interceptor: { attach: (name, h) => { hooks[name] = h; } },
  NativeFunction: function () { return () => 1; },
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[2], 'utf-8'), context);
const api = context.rpc.exports;
const KEYS = [0x10, 0x11, 0x12, 1, 2, 4, 0x51];
function call(name, args, value) {
  const self = {};
  const ret = new Ptr(value);
  ret.replace = v => { ret.v = Number(v instanceof Ptr ? v.v : v); };
  if (hooks[name].onEnter) hooks[name].onEnter.call(self, args.map(a => new Ptr(a)));
  if (hooks[name].onLeave) hooks[name].onLeave.call(self, ret);
  return ret.v & 0xffff;
}
function all() {
  const out = {};
  for (const k of KEYS) {
    out['GetAsyncKeyState ' + k] = call('GetAsyncKeyState', [k], 0x8000);
    out['GetKeyState ' + k] = call('GetKeyState', [k], 0xff80);
  }
  return out;
}
const out = { before: all() };
api.setFake(7, 10, 20, 500);
out.faking = all();
api.setKey(1, true);
api.setKey(0x31, true);
out.tool = {};
for (const k of [1, 0x31]) for (const name of ['GetAsyncKeyState', 'GetKeyState']) out.tool[name + k] = call(name, [k], 0);
api.setKey(1, false);
api.setKey(0x31, false);
for (const ch of [0x31, 0x30, 8, 0x21]) {
  [7, 0x102, ch, 0, 0, 0, 0].forEach((v, i) => { memory[100 + 4 * i] = v; });
  hooks.DispatchMessageW.onEnter.call({}, [new Ptr(100)]);
}
out.stats = api.stats();
api.clear();
out.cleared = all();
api.setFake(7, 10, 20, 500);
now += 501;
out.expired = all();
process.stdout.write(JSON.stringify(out));
