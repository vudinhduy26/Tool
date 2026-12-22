"""Chạy agent Frida thật (tooltip_text.AGENT_SOURCE) trên Node với Frida giả: hồi quy lỗi 13:25 ngày 22/12.

Chỗ gọi Túi B xajh.exe+0x98c55 là hàm ghép chuỗi dùng chung: cùng địa chỉ trả về còn ghép màu '^%02X%02X%02X'
(^FFFFFF = 255,255,255). Bản cũ khi theo dõi chỉ lọc địa chỉ nên đọc thành '255/255' và F7 dừng ngay đợt 0.
"""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tooltip_text import AGENT_SOURCE

HARNESS = Path(__file__).with_name("js") / "counter_agent_harness.js"


@unittest.skipUnless(shutil.which("node"), "cần Node.js để chạy agent JS")
class CounterAgentJsTests(unittest.TestCase):
    def run_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent = Path(tmp, "agent.js")
            agent.write_text(AGENT_SOURCE, encoding="utf-8")
            done = subprocess.run(["node", str(HARNESS), str(agent)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_shared_call_site_reads_only_the_bag_counter(self):
        out = self.run_agent()
        site = {s["addr"]: s for s in out["discover"]}
        self.assertEqual(site["0x498c55"]["values"], {"0/130": 25, "0/100": 25})  # Không có '255/255' (màu).
        watch = out["watch"]
        self.assertEqual([(s["addr"], s["out"]) for s in watch], [("0x498c55", "0/130")])
        self.assertEqual(list(watch[0]["recent"]), ["0/130"])  # Lọc định dạng + sức chứa: không 255/255, không 0/100.
        changed = out["watchChanged"]
        self.assertEqual(changed[0]["out"], "3/130")
        self.assertEqual(sorted(changed[0]["recent"]), ["0/130", "3/130"])


if __name__ == "__main__":
    unittest.main()
