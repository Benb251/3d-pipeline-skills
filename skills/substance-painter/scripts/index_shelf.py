"""Index Operator's local Substance Painter shelf (D:\\Sheft\\substance\\Sheft or similar).

Walks .spsm, .sbsar, .spmsk, .hdr, .exr, .sppr files (skipping .alg_meta folders),
categorizes assets, extracts pack/category/tags/size, and writes a JSON index.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List


SUPPORTED_EXTS = {
    ".spsm": "smart_material",
    ".sbsar": "material_or_generator",
    ".spmsk": "smart_mask",
    ".hdr": "environment",
    ".exr": "environment",
    ".sppr": "brush_or_preset",
}


def _classify_sbsar(rel_parts: tuple[str, ...]) -> str:
    top = rel_parts[0].lower() if rel_parts else ""
    if "generator" in top:
        return "generator"
    if "filter" in top:
        return "filter"
    if "procedural" in top:
        return "procedural"
    return "material"


def build_index(shelf_root: Path) -> Dict[str, Any]:
    assets: List[Dict[str, Any]] = []
    counts: Counter[str] = Counter()
    packs: Counter[str] = Counter()

    for path in sorted(shelf_root.rglob("*")):
        if not path.is_file():
            continue
        if any(part == ".alg_meta" for part in path.parts):
            continue
        ext = path.suffix.lower()
        if ext not in SUPPORTED_EXTS:
            continue

        rel = path.relative_to(shelf_root)
        parts = rel.parts
        kind = _classify_sbsar(parts) if ext == ".sbsar" else SUPPORTED_EXTS[ext]
        top_group = parts[0] if len(parts) > 1 else ""
        pack = parts[1] if len(parts) > 2 else top_group

        lower_rel = str(rel).lower()
        tags: List[str] = []
        for kw in (
            "stylized",
            "cartoon",
            "hand",
            "3dex",
            "jr_",
            "poligone",
            "wood",
            "metal",
            "iron",
            "steel",
            "brass",
            "leather",
            "bone",
            "horn",
            "rope",
            "fabric",
            "roughness",
            "edge",
            "cavity",
            "gradient",
            "tr-stylized",
            "tr_stylized",
        ):
            if kw in lower_rel:
                tags.append(kw.strip("_"))

        entry = {
            "name": path.stem,
            "kind": kind,
            "ext": ext,
            "top_group": top_group,
            "pack": pack,
            "rel_path": str(rel).replace("\\", "/"),
            "abs_path": str(path).replace("\\", "/"),
            "size_kb": round(path.stat().st_size / 1024.0, 1),
            "tags": tags,
        }
        assets.append(entry)
        counts[kind] += 1
        packs[f"{top_group}/{pack}"] += 1

    stylized_candidates = [
        a for a in assets
        if any(t in a["tags"] for t in ("stylized", "cartoon", "3dex", "jr", "poligone", "tr-stylized", "tr"))
        or "stylized" in a["rel_path"].lower()
        or "cartoon" in a["rel_path"].lower()
    ]

    return {
        "shelf_root": str(shelf_root).replace("\\", "/"),
        "total_assets": len(assets),
        "counts_by_kind": dict(counts.most_common()),
        "top_packs": dict(packs.most_common(40)),
        "stylized_highlight_count": len(stylized_candidates),
        "stylized_highlights": [
            {"name": a["name"], "kind": a["kind"], "pack": a["pack"], "abs_path": a["abs_path"]}
            for a in stylized_candidates
        ],
        "assets": assets,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Index local Substance Painter shelf directory.")
    parser.add_argument("--root", default=r"D:\Sheft\substance\Sheft")
    parser.add_argument(
        "--out",
        default=r"C:\Users\frog\.gemini\config\skills\substance-painter\references\operator_shelf_index.json",
    )
    args = parser.parse_args()

    root = Path(args.root)
    if not root.exists():
        raise FileNotFoundError(f"Shelf root not found: {root}")

    index = build_index(root)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(index, indent=2), encoding="utf-8")
    print(json.dumps({
        "out": str(out),
        "total_assets": index["total_assets"],
        "counts_by_kind": index["counts_by_kind"],
        "stylized_highlight_count": index["stylized_highlight_count"],
    }, indent=2))


if __name__ == "__main__":
    main()
