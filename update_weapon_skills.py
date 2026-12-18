"""Build the Weapon tab's skill catalog from the installed client, without editing it."""

import argparse
import json
import os
import struct
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path

from weapon_skill_catalog import CATALOG_PATH


SOURCE = Path("package/data/skills.data")
HEADER = struct.Struct("<4I")
SKILL_FIELDS = struct.Struct("<8I")
SCHOOLS = {
    2: ("Thiếu Lâm", "少林"),
    4: ("Võ Đang", "武当"),
    8: ("Hoa Sơn", "华山"),
    16: ("Hằng Sơn", "恒山"),
    32: ("Hành Sơn", "衡山"),
    64: ("Nhật Nguyệt", "日月"),
    128: ("Ngũ Độc", "五仙"),
    256: ("Tiêu Dao", "逍遥"),
    512: ("Đường Môn", "唐门"),
    1024: ("Nga My", "峨嵋"),
    2048: ("Độc Cô", "沧溟"),
}


def read_name(data: bytes, offset: int, length: int) -> str:
    name = data[offset:offset + length].decode("utf-16-le", errors="replace").split("\0", 1)[0]
    return " ".join(unicodedata.normalize("NFC", name).split())


def build_catalog(source: Path) -> dict:
    data = source.read_bytes()
    if len(data) < HEADER.size:
        raise ValueError("Tệp skills.data quá ngắn.")
    version, _signature, stride, count = HEADER.unpack_from(data)
    if version != 25 or stride != 424 or not count or HEADER.size + stride * count > len(data):
        raise ValueError("Phiên bản hoặc cấu trúc skills.data chưa được hỗ trợ.")

    anchors = set()
    rows = defaultdict(lambda: defaultdict(list))
    for index in range(count):
        offset = HEADER.size + index * stride
        id_, kind, mask, rank, group, _slot, active, flags = SKILL_FIELDS.unpack_from(data, offset + 104)
        if mask not in SCHOOLS:
            continue
        school, chinese = SCHOOLS[mask]
        internal = read_name(data, offset + 8, 64)
        name = read_name(data, offset + 72, 32)
        # The first mastery entries identify each class in this client format.
        if kind == 3 and internal == f"V1_{chinese}心法学习技能1":
            compact_name = name.casefold().replace(" ", "")
            if school.casefold().replace(" ", "") not in compact_name:
                raise ValueError(f"Mã môn phái {mask} không còn khớp {school}.")
            anchors.add(mask)
        # This profile includes the class combat entries seen on weapon tooltips.
        if not id_ or kind not in (0, 1, 5) or (rank, group, active, flags) != (40, 2, 1, 32):
            continue
        if not name or not any(char.isalpha() for char in name) or any(ord(char) > 0x1EFF for char in name):
            continue
        if "测试" in internal or name.casefold().startswith("thử"):
            continue
        if "子物体" in internal and (mask, name) != (32, "Bát Phương"):
            continue
        rows[mask][id_].append((chinese in internal or (mask == 128 and "五毒" in internal), name))

    if anchors != SCHOOLS.keys() or rows.keys() != SCHOOLS.keys():
        raise ValueError("Không xác minh được đủ môn phái trong bảng kỹ năng. Hãy kiểm tra bản client.")
    catalog = {}
    for mask, (school, _chinese) in SCHOOLS.items():
        skills = defaultdict(set)
        for id_, names in rows[mask].items():
            names = {name for preferred, name in names if preferred} or {name for _, name in names}
            for name in names:
                skills[name].add(id_)
        catalog[school] = {"mask": mask, "skills": {name: sorted(skills[name]) for name in sorted(skills, key=str.casefold)}}
    return {"source": SOURCE.as_posix(), "encoding": "UTF-16LE", "version": version, "schools": catalog}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-dir", type=Path, default=CATALOG_PATH.parent.parent, help="Thư mục Client của game")
    args = parser.parse_args()
    temporary = None
    try:
        catalog = build_catalog(args.game_dir / SOURCE)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CATALOG_PATH.parent,
                                         prefix=".weapon-skills-", suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            json.dump(catalog, output, indent=2, ensure_ascii=False)
            output.write("\n")
        os.replace(temporary, CATALOG_PATH)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Không cập nhật được danh sách kỹ năng: {exc}\n")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    schools = catalog["schools"]
    print(f"{len(schools)} môn phái, {sum(len(entry['skills']) for entry in schools.values())} kỹ năng.")
    for school, entry in schools.items():
        print(f"{school}: {len(entry['skills'])}")


if __name__ == "__main__":
    main()
