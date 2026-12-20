"""Locate the four random stats and following skill in a Bag B tooltip."""

import numpy as np
from PIL import Image


def tooltip_regions(image: Image.Image, mode: str) -> tuple[Image.Image, Image.Image] | None:
    w, h = image.size
    r, g, b = np.asarray(image.convert("RGB"), dtype=np.int16).transpose(2, 0, 1)
    green = (g >= 125) & (g - r >= 70) & (g - b >= 70)
    # Ignore the adjacent set panel. Recover the start of each row below.
    start = int(w * .35) if mode == "left" else 0
    end = int(w * .65) if mode == "right" else w
    ys = np.flatnonzero(green[:, start:end].sum(axis=1) >= 5)
    bands = [row for row in np.split(ys, np.flatnonzero(np.diff(ys) > 3) + 1)
             if len(row) >= 5]
    # Some clients also draw the skill in green.
    if len(bands) not in (4, 5):
        return None
    centers = np.array([(row[0] + row[-1]) / 2 for row in bands])
    pitch = float(np.median(np.diff(centers)))
    if pitch < 12 or np.max(abs(np.diff(centers) - pitch)) > pitch * .16:
        return None
    edges = []
    for row in bands[:4]:
        cols = np.flatnonzero(green[row].sum(axis=0) >= 2)
        visible = cols[(cols >= start) & (cols < end)]
        if len(visible) < 16:
            return None
        left = int(visible[0])
        for x in cols[cols < left][::-1]:
            if left - x > pitch * .7:
                break
            left = int(x)
        edges.append(left)
    if max(edges) - min(edges) > pitch * .35:
        return None
    x0 = max(0, min(edges) - round(pitch * .25))
    x1 = min(w, x0 + round(11 * pitch))
    top = round(centers[0] - pitch / 2)
    split = round(centers[3] + pitch / 2)
    bottom = round(centers[3] + pitch * 1.5)
    if top < 0 or bottom > h:
        return None
    # Trim the dark tail and the bright panel border before line recognition.
    skill = image.crop((x0, split, x1, bottom))
    cols = np.flatnonzero((np.asarray(skill.convert("RGB")).max(axis=2) >= 120).sum(axis=0) >= 2)
    if not len(cols) or cols[0] > pitch:
        return None
    gaps = np.flatnonzero(np.diff(cols) > pitch)
    last = int(cols[gaps[0]]) if len(gaps) else int(cols[-1])
    if last < 3 * pitch:
        return None
    skill = skill.crop((0, 0, min(skill.width, last + 5), skill.height))
    return skill, image.crop((x0, top, x1, split))
