"""Dò AUIEditBox riêng, không nhập phím, không click, không đăng ký F7."""
import argparse
import hashlib
import json
import time
from pathlib import Path

import win32gui

from virtual_hover import load_frida, window_pid

SHA256 = "b6d2116f04da8bdfa1223c9a5d74e8b73142281698d972fca378cbb334b4759f"
SOURCE = r"""
'use strict';
const main = Process.enumerateModules()[0];
let listener = null, timer = null, seq = 0, calls = 0, errors = 0;
let samples = new Map();
function stop() {
  if (listener) listener.detach();
  listener = null;
  if (timer) clearTimeout(timer);
  timer = null;
}
function observe(box, x, y) {
  if (!box.readPointer().equals(main.base.add(0x10856dc))) return;
  const dlg = box.add(0x10).readPointer();
  const left = dlg.add(0x9c).readS32() + box.add(0x84).readS32();
  const top = dlg.add(0xa0).readS32() + box.add(0x88).readS32();
  if (x < left || x >= left+90 || y < top || y >= top+42) return;
  const vt = dlg.readPointer();
  const type = vt.sub(4).readPointer().add(12).readPointer().add(8).readCString();
  if (!/^\.\?AV[A-Za-z0-9_]{1,80}@@$/.test(type)) throw Error('RTTI');
  const buf = box.add(0xb8).readPointer();
  const n = buf.sub(8).readS32();
  if (n < 0 || n > 9 || buf.add(n*2).readU16() !== 0) throw Error('length');
  const text = n ? buf.readUtf16String(n) : '';
  if (!/^[0-9]*$/.test(text) || text.length !== n ||
      !box.add(0xb8).readPointer().equals(buf) || buf.sub(8).readS32() !== n)
    throw Error('text');
  // Các tham chiếu trong dialog cần đối chiếu khi chuyển focus.
  const refs = [];
  for (let off=4; off<0x260; off+=4)
    if (dlg.add(off).readPointer().equals(box)) refs.push(off);
  const key = dlg.toString() + '/' + box.toString();
  const record = {seq:++seq, ms:Date.now(), key, type, left, top, refs, text};
  if (samples.size >= 8 && !samples.has(key)) throw Error('overflow');
  samples.set(key, [...(samples.get(key) || []).slice(-1), record]);
}
rpc.exports = {
  info() { return {pid:Process.id, path:main.path}; },
  start(x,y) {
    const render = main.base.add(0xbab100);
    if (Process.arch !== 'ia32' || !main.base.add(0x10856dc+32).readPointer().equals(render)
        || render.readU32() !== 0xa164 || render.add(0x15).readU32() !== 0x5624ec83)
      throw Error('Sai bản Render');
    listener = Interceptor.attach(render, { onEnter() {
      calls++;
      try { observe(this.context.ecx,x,y); } catch (_) { errors++; }
    }});
    timer = setTimeout(stop, 47000);
  },
  take() {
    const result = {calls, errors, samples:Array.from(samples.values()), active:!!listener};
    samples.clear();
    return result;
  },
  stop
};
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pid", type=int)
    args = parser.parse_args()
    print("Trong 6 giây, đưa chuột vào giữa ô SL trên popup đã mở và giữ yên.", flush=True)
    time.sleep(6)
    point = win32gui.GetCursorPos()
    hwnd = win32gui.WindowFromPoint(point)
    if window_pid(hwnd) != args.pid or win32gui.GetClassName(hwnd) != "XAJHElementClient Web Window":
        raise RuntimeError("Sai PID hoặc cửa sổ tại con trỏ")
    xy = win32gui.ScreenToClient(hwnd, point)
    session = load_frida().attach(args.pid)
    try:
        script = session.create_script(SOURCE)
        script.load()
        api = script.exports_sync
        info = api.info()
        path = Path(info["path"])
        if (info["pid"] != args.pid or path.name.lower() != "xajh.exe"
                or hashlib.sha256(path.read_bytes()).hexdigest() != SHA256):
            raise RuntimeError("Sai tiến trình hoặc bản game")
        api.start(*xy)
        try:
            print(json.dumps(dict(pid=args.pid, hwnd=hwnd, xy=xy, build=SHA256)), flush=True)
            until = time.monotonic() + 45
            while time.monotonic() < until:
                time.sleep(0.25)
                if window_pid(hwnd) != args.pid:
                    raise RuntimeError("Mất cửa sổ")
                data = api.take()
                print(json.dumps(data), flush=True)
                if not data["active"]:
                    break
        finally:
            api.stop()
    finally:
        session.detach()


if __name__ == "__main__":
    main()
