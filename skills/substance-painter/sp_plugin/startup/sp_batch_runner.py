"""
Substance 3D Painter startup plugin for headless-automated batch lookdev/texturing.

Reads SP_BATCH_SPEC (JSON path) and SP_BATCH_RESULT (JSON path) from environment.
If SP_BATCH_SPEC is unset, this plugin stays dormant so normal interactive
Substance Painter sessions remain unaffected.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

import substance_painter.application as sp_app
import substance_painter.baking as sp_baking
import substance_painter.colormanagement as sp_cm
import substance_painter.event as sp_event
import substance_painter.export as sp_export
import substance_painter.layerstack as sp_ls
import substance_painter.levels as sp_levels
import substance_painter.project as sp_project
import substance_painter.resource as sp_res
import substance_painter.source as sp_src
import substance_painter.textureset as sp_ts

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWidgets import QApplication


_RUNNER: Optional["BatchRunner"] = None


_LOG_FILE: Optional[Path] = None


def _log(msg: str) -> None:
    line = f"[sp_batch_runner] {msg}"
    print(line, flush=True)
    if _LOG_FILE is not None:
        try:
            with open(_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass


def _channel_from_name(name: str) -> sp_ts.ChannelType:
    mapping = {
        "BaseColor": sp_ts.ChannelType.BaseColor,
        "Height": sp_ts.ChannelType.Height,
        "Roughness": sp_ts.ChannelType.Roughness,
        "Metallic": sp_ts.ChannelType.Metallic,
        "Normal": sp_ts.ChannelType.Normal,
        "AO": sp_ts.ChannelType.AO,
        "Opacity": sp_ts.ChannelType.Opacity,
        "Emissive": sp_ts.ChannelType.Emissive,
        "Specular": sp_ts.ChannelType.Specular,
        "Glossiness": sp_ts.ChannelType.Glossiness,
    }
    if name not in mapping:
        raise ValueError(f"Unsupported ChannelType: {name}")
    return mapping[name]


def _blend_from_name(name: str) -> sp_ls.BlendingMode:
    val = getattr(sp_ls.BlendingMode, name, None)
    if val is not None:
        return val
    target = _norm_key(name)
    avail = [k for k in dir(sp_ls.BlendingMode) if not k.startswith("_")]
    for k in avail:
        if _norm_key(k) == target:
            return getattr(sp_ls.BlendingMode, k)
    raise ValueError(f"Unsupported BlendingMode: {name}; available={avail}")


def _projection_from_name(name: str) -> sp_ls.ProjectionMode:
    val = getattr(sp_ls.ProjectionMode, name, None)
    if val is None:
        raise ValueError(f"Unsupported ProjectionMode: {name}")
    return val


def _find_enum_value(prop: Any, *substrings: str) -> Optional[int]:
    if not hasattr(prop, "enum_values"):
        return None
    enums = prop.enum_values()
    if not enums:
        return None
    for sub in substrings:
        sl = sub.lower()
        for label, val in enums.items():
            if label.lower() == sl:
                return val
        for label, val in enums.items():
            if sl in label.lower():
                return val
    return None


def _sanitize_value(v: Any) -> Any:
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, dict) and "color" in v:
        c = v["color"]
        cs_name = str(v.get("color_space", "sRGB")).lower()
        cs = sp_cm.GenericColorSpace.Raw if cs_name == "raw" else sp_cm.GenericColorSpace.sRGB
        return sp_cm.Color(float(c[0]), float(c[1]), float(c[2]), cs)
    if isinstance(v, (list, tuple)):
        return tuple(_sanitize_value(x) for x in v)
    return v


def _sanitize_substance_params(raw_params: Dict[str, Any]) -> Dict[str, Any]:
    """Substance SourceSubstance.set_parameters rejects Python bools; convert recursively and resolve color dicts."""
    return {k: _sanitize_value(v) for k, v in raw_params.items()}


_RESOURCE_INDEX: List[sp_res.Resource] = []
_IMPORTED_RESOURCES: Dict[str, sp_res.ResourceID] = {}

_USAGE_MAP: Dict[str, sp_res.Usage] = {
    "smart_material": sp_res.Usage.SMART_MATERIAL,
    "smart_mask": sp_res.Usage.SMART_MASK,
    "generator": sp_res.Usage.GENERATOR,
    "filter": sp_res.Usage.FILTER,
    "export": sp_res.Usage.EXPORT,
    "material": sp_res.Usage.BASE_MATERIAL,
    "procedural": sp_res.Usage.PROCEDURAL,
    "texture": sp_res.Usage.TEXTURE,
}


def _usage_from_name(name: Optional[str], default: sp_res.Usage = sp_res.Usage.TEXTURE) -> sp_res.Usage:
    if not name:
        return default
    key = name.strip().lower()
    if key in _USAGE_MAP:
        return _USAGE_MAP[key]
    for k, v in _USAGE_MAP.items():
        if _norm_key(k) == _norm_key(key):
            return v
    raise ValueError(f"Unsupported resource usage: {name}; valid={sorted(_USAGE_MAP.keys())}")


def _import_external_resource(
    file_path: str,
    usage_hint: Optional[str] = None,
    alias: Optional[str] = None,
) -> sp_res.ResourceID:
    """Import an external .spsm/.sbsar/.spmsk/texture file into the active project."""
    p = Path(file_path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"External resource file not found: {p}")
    ext_default = {
        ".spsm": "smart_material",
        ".spmsk": "smart_mask",
        ".sbsar": usage_hint or "material",
    }.get(p.suffix.lower(), usage_hint or "texture")
    eff_hint = usage_hint or ext_default
    usage_enum = _usage_from_name(eff_hint, sp_res.Usage.TEXTURE)
    cache_key = f"file::{p}::{usage_enum.name}"
    if cache_key in _IMPORTED_RESOURCES:
        return _IMPORTED_RESOURCES[cache_key]
    if alias and alias in _IMPORTED_RESOURCES:
        return _IMPORTED_RESOURCES[alias]

    res_name = alias or p.stem
    imported = sp_res.import_project_resource(str(p), usage_enum, name=res_name)
    rid = imported.identifier()
    if imported.type() == sp_res.Type.SUBSTANCE_PACKAGE and eff_hint in ("generator", "filter", "material", "procedural"):
        children = imported.children()
        picked = None
        for ch in children:
            if ch.type() == sp_res.Type.SUBSTANCE and usage_enum in ch.usages():
                picked = ch
                break
        if picked is None:
            for ch in children:
                if ch.type() == sp_res.Type.SUBSTANCE:
                    picked = ch
                    break
        if picked is not None:
            rid = picked.identifier()

    _IMPORTED_RESOURCES[cache_key] = rid
    if alias:
        _IMPORTED_RESOURCES[alias] = rid
    _log(f"Imported external resource '{res_name}' ({usage_enum.name}) -> {rid.context}/{rid.name} ({p})")
    return rid


def _resolve_spec_resource(
    spec_dict: Dict[str, Any],
    default_usage: Optional[str] = None,
) -> sp_res.ResourceID:
    """Resolve resource either from an explicit 'file' path or shelf/alias 'resource'."""
    if spec_dict.get("file"):
        return _import_external_resource(
            spec_dict["file"],
            usage_hint=spec_dict.get("usage", default_usage),
            alias=spec_dict.get("name") or spec_dict.get("resource"),
        )
    return _resolve_resource(
        spec_dict["resource"],
        context=spec_dict.get("context", "starter_assets"),
        usage_hint=spec_dict.get("usage", default_usage),
    )


def _ensure_resource_index() -> List[sp_res.Resource]:
    global _RESOURCE_INDEX
    if _RESOURCE_INDEX:
        return _RESOURCE_INDEX
    raw = sp_res.search(sp_res.StandardQuery.SHELVES_RESOURCES)
    flat: List[sp_res.Resource] = []
    for r in raw:
        flat.append(r)
        try:
            if r.type() == sp_res.Type.SUBSTANCE_PACKAGE:
                flat.extend(r.children())
        except Exception:
            pass
    _RESOURCE_INDEX = flat
    _log(f"Indexed {len(_RESOURCE_INDEX)} shelf resources (including package graphs).")
    return _RESOURCE_INDEX


def _norm_key(s: str) -> str:
    return "".join(ch for ch in s.lower() if ch.isalnum())


def _resolve_resource(
    name: str,
    context: str = "starter_assets",
    usage_hint: Optional[str] = None,
) -> sp_res.ResourceID:
    """Resolve an imported project resource or shelf resource by name/gui_name."""
    if name in _IMPORTED_RESOURCES:
        return _IMPORTED_RESOURCES[name]
    need_substance = usage_hint in ("generator", "filter", "material", "procedural")
    target_usage = _USAGE_MAP.get(usage_hint) if usage_hint else None
    target_norm = _norm_key(name)

    try:
        pool = _ensure_resource_index()

        def _usable(r: sp_res.Resource) -> bool:
            if need_substance and r.type() != sp_res.Type.SUBSTANCE:
                return False
            if target_usage is not None and target_usage not in r.usages():
                return False
            return True

        candidates = [r for r in pool if _usable(r)]
        # Pass 1: exact identifier name, package name, leaf graph name, or gui_name (preferring matching context)
        for prefer_ctx in (True, False):
            for r in candidates:
                rid = r.identifier()
                parts = rid.name.split("/")
                pkg_name = parts[0]
                leaf_name = parts[-1]
                if prefer_ctx and context and rid.context != context:
                    continue
                if rid.name == name or pkg_name == name or leaf_name == name or r.gui_name() == name:
                    return rid
        # Pass 2: normalized name, package name, leaf graph name, or gui_name match
        for prefer_ctx in (True, False):
            for r in candidates:
                rid = r.identifier()
                parts = rid.name.split("/")
                pkg_name = parts[0]
                leaf_name = parts[-1]
                if prefer_ctx and context and rid.context != context:
                    continue
                if (
                    _norm_key(rid.name) == target_norm
                    or _norm_key(pkg_name) == target_norm
                    or _norm_key(leaf_name) == target_norm
                    or _norm_key(r.gui_name()) == target_norm
                ):
                    return rid
        # Pass 3: relaxed without usage filter if still Substance required
        if need_substance:
            for r in pool:
                if r.type() == sp_res.Type.SUBSTANCE:
                    rid = r.identifier()
                    parts = rid.name.split("/")
                    pkg_name = parts[0]
                    leaf_name = parts[-1]
                    if (
                        _norm_key(rid.name) == target_norm
                        or _norm_key(pkg_name) == target_norm
                        or _norm_key(leaf_name) == target_norm
                        or _norm_key(r.gui_name()) == target_norm
                    ):
                        return rid
        sample_names = [f"{r.identifier().name}({r.gui_name()})" for r in candidates[:15]]
        _log(f"WARNING: Could not match '{name}' (usage={usage_hint}). Sample candidates: {sample_names}")
    except Exception as exc:
        _log(f"Resource search warning for '{name}': {exc}")
    return sp_res.ResourceID(context=context, name=name)


def _apply_params_to_source(src: Any, params: Dict[str, Any]) -> None:
    if not params:
        return
    clean = _sanitize_substance_params(params)
    avail = src.get_parameters() if hasattr(src, "get_parameters") else {}
    if not avail:
        src.set_parameters(clean)
        return
    avail_by_norm = {_norm_key(ak): ak for ak in avail.keys()}
    matched: Dict[str, Any] = {}
    missing: List[str] = []
    for k, v in clean.items():
        if k in avail:
            matched[k] = v
        elif _norm_key(k) in avail_by_norm:
            matched[avail_by_norm[_norm_key(k)]] = v
        else:
            missing.append(k)
    if missing:
        _log(f"  Skipped unknown source parameters {missing}; available={sorted(avail.keys())}")
    if matched:
        src.set_parameters(matched)


def _insert_position(parent_ref: Any, stack_kind: Optional[sp_ls.NodeStack], prev_node: Optional[Any]) -> sp_ls.InsertPosition:
    if prev_node is not None:
        return sp_ls.InsertPosition.above_node(prev_node)
    if stack_kind is None:
        return sp_ls.InsertPosition.from_textureset_stack(parent_ref)
    return sp_ls.InsertPosition.inside_node(parent_ref, stack_kind)


def _mesh_map_from_name(name: str) -> sp_ts.MeshMapUsage:
    val = getattr(sp_ts.MeshMapUsage, name, None)
    if val is None:
        raise ValueError(f"Unsupported MeshMapUsage: {name}")
    return val


def _apply_projection(node: Any, spec: Dict[str, Any]) -> None:
    if not hasattr(node, "set_projection_mode"):
        return
    proj_name = spec.get("projection")
    if proj_name:
        node.set_projection_mode(_projection_from_name(proj_name))
    has_proj_overrides = any(
        k in spec for k in ("tiling", "scale", "rotation", "offset", "hardness", "scale_3d", "rotation_3d", "offset_3d")
    )
    if not has_proj_overrides or not hasattr(node, "get_projection_parameters"):
        return
    try:
        pp = node.get_projection_parameters()
        if pp is None:
            return
        uv_tr = getattr(pp, "uv_transformation", None)
        if uv_tr is not None:
            if "scale" in spec:
                s = spec["scale"]
                if hasattr(sp_ls, "ScaleMode"):
                    uv_tr.scale_mode = sp_ls.ScaleMode.Factors
                uv_tr.scale = [float(s), float(s)] if isinstance(s, (int, float)) else [float(s[0]), float(s[1])]
            elif "tiling" in spec:
                t = float(spec["tiling"])
                if hasattr(sp_ls, "ScaleMode"):
                    uv_tr.scale_mode = sp_ls.ScaleMode.Factors
                uv_tr.scale = [t, t]
            if "rotation" in spec:
                uv_tr.rotation = float(spec["rotation"])
            if "offset" in spec and getattr(pp, "projection_3d", None) is None:
                o = spec["offset"]
                uv_tr.offset = [float(o[0]), float(o[1])]
        p3d = getattr(pp, "projection_3d", None)
        if p3d is not None:
            if "scale_3d" in spec:
                s3 = spec["scale_3d"]
                p3d.scale = [float(s3), float(s3), float(s3)] if isinstance(s3, (int, float)) else [float(x) for x in s3]
            if "rotation_3d" in spec:
                p3d.rotation = [float(x) for x in spec["rotation_3d"]]
            if "offset_3d" in spec:
                p3d.offset = [float(x) for x in spec["offset_3d"]]
        if "hardness" in spec and hasattr(pp, "hardness"):
            pp.hardness = float(spec["hardness"])
        node.set_projection_parameters(pp)
    except Exception as exc:
        _log(f"  Projection params warning on '{spec.get('name', '')}': {exc}")


def _build_levels_params(cfg: Dict[str, Any]) -> Any:
    keys = ("input_min", "input_max", "gamma", "output_min", "output_max")
    is_rgb = any(isinstance(cfg.get(k), (list, tuple)) for k in keys if k in cfg)
    if is_rgb:
        def _rgb(k: str, default: float) -> tuple:
            v = cfg.get(k, default)
            if isinstance(v, (list, tuple)):
                return (float(v[0]), float(v[1]), float(v[2]))
            return (float(v), float(v), float(v))
        return sp_levels.LevelsParamsRGB(
            input_min=_rgb("input_min", 0.0),
            input_max=_rgb("input_max", 1.0),
            gamma=_rgb("gamma", 1.0),
            output_min=_rgb("output_min", 0.0),
            output_max=_rgb("output_max", 1.0),
            clamp=bool(cfg.get("clamp", True)),
        )
    return sp_levels.LevelsParamsMono(
        input_min=float(cfg.get("input_min", 0.0)),
        input_max=float(cfg.get("input_max", 1.0)),
        gamma=float(cfg.get("gamma", 1.0)),
        output_min=float(cfg.get("output_min", 0.0)),
        output_max=float(cfg.get("output_max", 1.0)),
        clamp=bool(cfg.get("clamp", True)),
    )


def _apply_levels(fx_node: Any, fx_spec: Dict[str, Any], is_mask: bool) -> None:
    if not is_mask and fx_spec.get("channel"):
        fx_node.affected_channel = _channel_from_name(fx_spec["channel"])
    cfg = fx_spec.get("params", fx_spec)
    lp = _build_levels_params(cfg)
    fx_node.set_parameters(lp)


def _bind_anchor_source(
    target_obj: Any,
    key_or_ch: Any,
    ref_cfg: Dict[str, Any],
    anchors: Dict[str, Any],
) -> None:
    anchor_name = ref_cfg["anchor"]
    if anchor_name not in anchors:
        raise KeyError(f"AnchorPoint '{anchor_name}' not found; available={sorted(anchors.keys())}")
    ref = target_obj.set_source(key_or_ch, anchors[anchor_name])
    if isinstance(ref, sp_src.SourceReference):
        if "referenced_channel" in ref_cfg:
            try:
                ref.referenced_channel = _channel_from_name(ref_cfg["referenced_channel"])
            except Exception as exc:
                _log(f"  Anchor referenced_channel note on '{anchor_name}': {exc}")
        if "levels" in ref_cfg and isinstance(ref_cfg["levels"], dict):
            try:
                ref.set_levels(_build_levels_params(ref_cfg["levels"]))
            except Exception as exc:
                _log(f"  Anchor levels warning on '{anchor_name}': {exc}")


def _apply_substance_inputs(
    src: Any,
    inputs_spec: Dict[str, Any],
    anchors: Dict[str, Any],
) -> None:
    if not inputs_spec or not hasattr(src, "image_inputs"):
        return
    avail = list(src.image_inputs)
    avail_by_norm = {_norm_key(x): x for x in avail}
    for req_k, req_v in inputs_spec.items():
        if req_k in avail:
            inp_id = req_k
        elif _norm_key(req_k) in avail_by_norm:
            inp_id = avail_by_norm[_norm_key(req_k)]
        else:
            _log(f"  Skipped unknown image input '{req_k}'; available={avail}")
            continue
        if isinstance(req_v, dict) and "anchor" in req_v:
            _bind_anchor_source(src, inp_id, req_v, anchors)
        elif isinstance(req_v, dict) and ("resource" in req_v or "file" in req_v):
            rid = _resolve_spec_resource(req_v)
            src.set_source(inp_id, rid)


def _apply_effects_stack(
    node: Any,
    stack_kind: sp_ls.NodeStack,
    effects_spec: List[Dict[str, Any]],
    anchors: Dict[str, Any],
) -> None:
    is_mask = stack_kind == sp_ls.NodeStack.Mask
    prev_fx = None
    for fx_spec in effects_spec:
        fx_type = fx_spec["type"]
        pos = _insert_position(node, stack_kind, prev_fx)
        fx_node = None

        if fx_type == "smart_mask":
            rid = _resolve_spec_resource(fx_spec, default_usage="smart_mask")
            fx_node = sp_ls.insert_smart_mask(pos, rid)
        elif fx_type == "generator":
            rid = _resolve_spec_resource(fx_spec, default_usage="generator")
            fx_node = sp_ls.insert_generator_effect(pos, rid)
            if not is_mask and fx_spec.get("channels") and hasattr(fx_node, "active_channels"):
                fx_node.active_channels = {_channel_from_name(c) for c in fx_spec["channels"]}
            if hasattr(fx_node, "get_source"):
                try:
                    src = fx_node.get_source()
                    if fx_spec.get("inputs"):
                        _apply_substance_inputs(src, fx_spec["inputs"], anchors)
                    if fx_spec.get("params"):
                        _apply_params_to_source(src, fx_spec["params"])
                except Exception as exc:
                    _log(f"  Generator config warning on {fx_spec.get('resource') or fx_spec.get('file')}: {exc}")
        elif fx_type == "filter":
            rid = _resolve_spec_resource(fx_spec, default_usage="filter")
            fx_node = sp_ls.insert_filter_effect(pos, rid)
            if not is_mask and fx_spec.get("channels") and hasattr(fx_node, "active_channels"):
                fx_node.active_channels = {_channel_from_name(c) for c in fx_spec["channels"]}
            if hasattr(fx_node, "get_source"):
                try:
                    src = fx_node.get_source()
                    if fx_spec.get("inputs"):
                        _apply_substance_inputs(src, fx_spec["inputs"], anchors)
                    if fx_spec.get("params"):
                        _apply_params_to_source(src, fx_spec["params"])
                except Exception as exc:
                    _log(f"  Filter config warning on {fx_spec.get('resource') or fx_spec.get('file')}: {exc}")
        elif fx_type == "fill":
            fx_node = sp_ls.insert_fill(pos)
            if "value" in fx_spec:
                val = float(fx_spec["value"])
                fx_node.set_source(None, sp_cm.Color(val, val, val, sp_cm.GenericColorSpace.Raw))
            elif "color" in fx_spec:
                r, g, b = fx_spec["color"]
                fx_node.set_source(None, sp_cm.Color(float(r), float(g), float(b), sp_cm.GenericColorSpace.sRGB))
            elif "anchor" in fx_spec:
                _bind_anchor_source(fx_node, None, fx_spec, anchors)
            elif "resource" in fx_spec or "file" in fx_spec:
                rid = _resolve_spec_resource(fx_spec, default_usage="procedural")
                src = fx_node.set_source(None, rid)
                if fx_spec.get("inputs"):
                    _apply_substance_inputs(src, fx_spec["inputs"], anchors)
                if fx_spec.get("params"):
                    _apply_params_to_source(src, fx_spec["params"])
            _apply_projection(fx_node, fx_spec)
        elif fx_type == "levels":
            fx_node = sp_ls.insert_levels_effect(pos)
            _apply_levels(fx_node, fx_spec, is_mask=is_mask)
        elif fx_type == "anchor_point":
            ap_name = fx_spec["name"]
            fx_node = sp_ls.insert_anchor_point_effect(pos, ap_name)
            anchors[ap_name] = fx_node
            _log(f"  Registered AnchorPoint '{ap_name}' ({'Mask' if is_mask else 'Content'})")
        elif fx_type == "color_selection":
            fx_node = sp_ls.insert_color_selection_effect(pos)
            cur = fx_node.get_parameters()
            stack_id = node.get_stack().material().get_mesh_map_resource(sp_ts.MeshMapUsage.ID)
            id_res = cur.id_mask if cur.id_mask is not None else stack_id
            _log(f"  color_selection '{fx_spec.get('name', '')}': cur.id_mask={cur.id_mask}, stack_id={stack_id}")
            bg_c = (
                sp_ls.ColorSelectionBackgroundColor.White
                if fx_spec.get("background", "Black").lower() == "white"
                else sp_ls.ColorSelectionBackgroundColor.Black
            )
            cs_name = str(fx_spec.get("color_space", "Raw")).lower()
            if cs_name == "working":
                cspace = sp_cm.GenericColorSpace.Working
            elif cs_name == "srgb":
                cspace = sp_cm.GenericColorSpace.sRGB
            elif cs_name == "raw":
                cspace = sp_cm.GenericColorSpace.Raw
            else:
                cspace = None
            cols = [
                sp_cm.Color(float(c[0]), float(c[1]), float(c[2]), cspace)
                for c in fx_spec.get("colors", [])
            ]
            new_p = sp_ls.ColorSelectionEffectParams(
                id_res,
                float(fx_spec.get("output_value", 1.0)),
                float(fx_spec.get("hardness", 0.90)),
                float(fx_spec.get("tolerance", 0.22)),
                bg_c,
                cols,
            )
            fx_node.set_parameters(new_p)
        else:
            raise ValueError(f"Unsupported effect type: {fx_type}")

        if isinstance(fx_node, list):
            if fx_node:
                prev_fx = fx_node[-1]
        elif fx_node is not None and fx_type != "anchor_point":
            if fx_spec.get("name") and hasattr(fx_node, "set_name"):
                fx_node.set_name(fx_spec["name"])
            if is_mask:
                if fx_spec.get("blend") and hasattr(fx_node, "set_blending_mode"):
                    fx_node.set_blending_mode(_blend_from_name(fx_spec["blend"]))
                if "opacity" in fx_spec and hasattr(fx_node, "set_opacity"):
                    fx_node.set_opacity(float(fx_spec["opacity"]))
            else:
                ch_list = list(fx_node.active_channels) if hasattr(fx_node, "active_channels") else []
                if fx_spec.get("blend") and hasattr(fx_node, "set_blending_mode"):
                    bmode = _blend_from_name(fx_spec["blend"])
                    if ch_list:
                        for ch in ch_list:
                            fx_node.set_blending_mode(bmode, ch)
                    else:
                        fx_node.set_blending_mode(bmode)
                if "opacity" in fx_spec and hasattr(fx_node, "set_opacity"):
                    op = float(fx_spec["opacity"])
                    if ch_list:
                        for ch in ch_list:
                            fx_node.set_opacity(op, ch)
                    else:
                        fx_node.set_opacity(op)
        if fx_node is not None and not isinstance(fx_node, list):
            prev_fx = fx_node


def _apply_mask(node: Any, mask_spec: Dict[str, Any], anchors: Dict[str, Any]) -> None:
    bg_name = mask_spec.get("background", "Black")
    bg = sp_ls.MaskBackground.White if bg_name.lower() == "white" else sp_ls.MaskBackground.Black
    node.add_mask(bg)
    _apply_effects_stack(node, sp_ls.NodeStack.Mask, mask_spec.get("effects", []), anchors)


def _configure_fill_node(
    node: Any,
    layer_spec: Dict[str, Any],
    anchors: Dict[str, Any],
    preserve_existing_channels: bool = False,
) -> None:
    if "material" in layer_spec:
        mat_spec = layer_spec["material"]
        rid = _resolve_spec_resource(mat_spec, default_usage="material")
        src = node.set_material_source(rid)
        if mat_spec.get("inputs"):
            _apply_substance_inputs(src, mat_spec["inputs"], anchors)
        if mat_spec.get("params"):
            _apply_params_to_source(src, mat_spec["params"])

    channels_spec: Dict[str, Any] = layer_spec.get("channels", {})
    if channels_spec:
        active = {_channel_from_name(ch_name) for ch_name in channels_spec.keys()}
        if preserve_existing_channels and hasattr(node, "active_channels"):
            active = set(node.active_channels) | active
        node.active_channels = active
        for ch_name, ch_val in channels_spec.items():
            ch = _channel_from_name(ch_name)
            if isinstance(ch_val, dict):
                if "color" in ch_val:
                    r, g, b = ch_val["color"]
                    node.set_source(ch, sp_cm.Color(float(r), float(g), float(b), sp_cm.GenericColorSpace.sRGB))
                elif "value" in ch_val:
                    v = float(ch_val["value"])
                    node.set_source(ch, sp_cm.Color(v, v, v, sp_cm.GenericColorSpace.Raw))
                elif "anchor" in ch_val:
                    _bind_anchor_source(node, ch, ch_val, anchors)
                elif "resource" in ch_val or "file" in ch_val:
                    rid = _resolve_spec_resource(ch_val)
                    src = node.set_source(ch, rid)
                    if ch_val.get("inputs"):
                        _apply_substance_inputs(src, ch_val["inputs"], anchors)
                    if ch_val.get("params"):
                        _apply_params_to_source(src, ch_val["params"])
                if ch_val.get("blend"):
                    node.set_blending_mode(_blend_from_name(ch_val["blend"]), ch)
                if "opacity" in ch_val:
                    node.set_opacity(float(ch_val["opacity"]), ch)
            elif isinstance(ch_val, (list, tuple)) and len(ch_val) == 3:
                r, g, b = ch_val
                node.set_source(ch, sp_cm.Color(float(r), float(g), float(b), sp_cm.GenericColorSpace.sRGB))
            elif isinstance(ch_val, (int, float)):
                v = float(ch_val)
                node.set_source(ch, sp_cm.Color(v, v, v, sp_cm.GenericColorSpace.Raw))

    if layer_spec.get("blend"):
        bmode = _blend_from_name(layer_spec["blend"])
        for ch in node.active_channels:
            node.set_blending_mode(bmode, ch)

    if "opacity" in layer_spec:
        op = float(layer_spec["opacity"])
        for ch in node.active_channels:
            node.set_opacity(op, ch)

    _apply_projection(node, layer_spec)


def _json_safe(val: Any) -> Any:
    if isinstance(val, (bool, int, float, str)) or val is None:
        return val
    if hasattr(val, "sRGB"):
        try:
            return {"color_srgb": [round(float(x), 4) for x in val.sRGB]}
        except Exception:
            pass
    if isinstance(val, (list, tuple)):
        return [_json_safe(x) for x in val]
    if isinstance(val, dict):
        return {str(k): _json_safe(v) for k, v in val.items()}
    return repr(val)


def _dump_source_info(src: Any) -> Dict[str, Any]:
    info: Dict[str, Any] = {"source_class": type(src).__name__}
    if hasattr(src, "get_color"):
        try:
            c = src.get_color()
            info["color_srgb"] = [round(float(x), 4) for x in c.sRGB]
        except Exception as exc:
            info["color_error"] = str(exc)
    if hasattr(src, "resource_id"):
        try:
            rid = src.resource_id
            info["resource_id"] = {"context": rid.context, "name": rid.name}
        except Exception:
            pass
    if hasattr(src, "image_inputs"):
        try:
            info["image_inputs"] = list(src.image_inputs)
        except Exception:
            pass
    if hasattr(src, "get_parameters"):
        try:
            info["params"] = {str(k): _json_safe(v) for k, v in src.get_parameters().items()}
        except Exception as exc:
            info["params_error"] = str(exc)
    return info


def _dump_node_tree(node: Any, is_mask_stack: bool = False) -> Dict[str, Any]:
    ntype = str(node.get_type()).split(".")[-1] if hasattr(node, "get_type") else type(node).__name__
    out: Dict[str, Any] = {
        "name": node.get_name() if hasattr(node, "get_name") else repr(node),
        "type": ntype,
        "visible": bool(node.is_visible()) if hasattr(node, "is_visible") else True,
    }
    if is_mask_stack:
        try:
            out["blend"] = str(node.get_blending_mode()).split(".")[-1]
            out["opacity"] = round(float(node.get_opacity()), 4)
        except Exception:
            pass
    elif hasattr(node, "active_channels"):
        try:
            ch_list = list(node.active_channels)
            out["active_channels"] = [str(c).split(".")[-1] for c in ch_list]
            blends: Dict[str, Any] = {}
            for ch in ch_list:
                ch_name = str(ch).split(".")[-1]
                try:
                    blends[ch_name] = {
                        "blend": str(node.get_blending_mode(ch)).split(".")[-1],
                        "opacity": round(float(node.get_opacity(ch)), 4),
                    }
                except Exception:
                    pass
            if blends:
                out["channel_blending"] = blends
        except Exception:
            pass

    if hasattr(node, "source_mode"):
        try:
            smode = node.source_mode
            out["source_mode"] = str(smode).split(".")[-1]
            if smode == sp_src.SourceMode.Material:
                out["material_source"] = _dump_source_info(node.get_material_source())
            elif smode == sp_src.SourceMode.Split:
                ch_srcs: Dict[str, Any] = {}
                for ch in list(node.active_channels):
                    try:
                        ch_srcs[str(ch).split(".")[-1]] = _dump_source_info(node.get_source(ch))
                    except Exception as exc:
                        ch_srcs[str(ch).split(".")[-1]] = {"error": str(exc)}
                out["channel_sources"] = ch_srcs
            else:
                out["source"] = _dump_source_info(node.get_source(None))
        except Exception as exc:
            out["source_error"] = str(exc)
    elif hasattr(node, "get_source"):
        try:
            src = node.get_source()
            if src is not None:
                out["source"] = _dump_source_info(src)
        except Exception:
            pass

    if hasattr(node, "get_parameters"):
        try:
            out["effect_params"] = _json_safe(node.get_parameters())
        except Exception:
            pass

    if hasattr(node, "content_effects"):
        try:
            ce = list(node.content_effects())
            if ce:
                out["content_effects"] = [_dump_node_tree(e, is_mask_stack=False) for e in ce]
        except Exception:
            pass

    if hasattr(node, "has_mask") and node.has_mask():
        try:
            out["mask"] = {
                "enabled": bool(node.is_mask_enabled()),
                "background": str(node.get_mask_background()).split(".")[-1],
                "effects": [_dump_node_tree(e, is_mask_stack=True) for e in list(node.mask_effects())],
            }
        except Exception as exc:
            out["mask_error"] = str(exc)

    if hasattr(node, "sub_layers"):
        try:
            out["sub_layers"] = [_dump_node_tree(s, is_mask_stack=False) for s in list(node.sub_layers())]
        except Exception:
            pass

    return out


def _collect_node_targets(root_node: Any) -> tuple[Dict[str, tuple[Any, bool]], Dict[str, tuple[Any, bool]], List[str]]:
    exact_map: Dict[str, tuple[Any, bool]] = {}
    norm_map: Dict[str, tuple[Any, bool]] = {}
    all_paths: List[str] = []

    def _walk(node: Any, prefix: str, in_mask: bool) -> None:
        name = node.get_name() if hasattr(node, "get_name") else repr(node)
        path = f"{prefix}/{name}" if prefix else name
        all_paths.append(path)
        exact_map.setdefault(path, (node, in_mask))
        exact_map.setdefault(name, (node, in_mask))
        norm_map.setdefault(_norm_key(path), (node, in_mask))
        norm_map.setdefault(_norm_key(name), (node, in_mask))

        if hasattr(node, "content_effects"):
            try:
                for fx in node.content_effects():
                    _walk(fx, f"{path}/Content", False)
            except Exception:
                pass
        if hasattr(node, "has_mask") and node.has_mask():
            try:
                for fx in node.mask_effects():
                    _walk(fx, f"{path}/Mask", True)
            except Exception:
                pass
        if hasattr(node, "sub_layers"):
            try:
                for sub in node.sub_layers():
                    _walk(sub, path, False)
            except Exception:
                pass

    if hasattr(root_node, "sub_layers"):
        for sub in root_node.sub_layers():
            _walk(sub, "", False)
    _walk(root_node, "__root__", False)
    return exact_map, norm_map, all_paths


def _apply_sublayer_overrides(
    root_node: Any,
    overrides: List[Dict[str, Any]],
    anchors: Dict[str, Any],
) -> None:
    if not overrides:
        return
    exact_map, norm_map, all_paths = _collect_node_targets(root_node)
    for ov in overrides:
        target_key = ov["target"]
        found = exact_map.get(target_key) or norm_map.get(_norm_key(target_key))
        if not found:
            _log(f"  Override target '{target_key}' not found in smart material. Available={all_paths}")
            continue
        tnode, in_mask = found
        _log(f"  Applying override to '{target_key}' (in_mask={in_mask}, type={type(tnode).__name__})")

        if "visible" in ov and hasattr(tnode, "set_visible"):
            tnode.set_visible(bool(ov["visible"]))

        if "blend" in ov and hasattr(tnode, "set_blending_mode"):
            bmode = _blend_from_name(ov["blend"])
            if in_mask:
                tnode.set_blending_mode(bmode)
            else:
                chans = list(tnode.active_channels) if hasattr(tnode, "active_channels") else [sp_ts.ChannelType.BaseColor]
                for ch in chans:
                    try:
                        tnode.set_blending_mode(bmode, ch)
                    except Exception:
                        pass

        if "opacity" in ov and hasattr(tnode, "set_opacity"):
            op = float(ov["opacity"])
            if in_mask:
                tnode.set_opacity(op)
            else:
                chans = list(tnode.active_channels) if hasattr(tnode, "active_channels") else [sp_ts.ChannelType.BaseColor]
                for ch in chans:
                    try:
                        tnode.set_opacity(op, ch)
                    except Exception:
                        pass

        if "channel_blends" in ov and not in_mask:
            for ch_name, cb_cfg in ov["channel_blends"].items():
                ch = _channel_from_name(ch_name)
                if isinstance(cb_cfg, dict):
                    if cb_cfg.get("blend") and hasattr(tnode, "set_blending_mode"):
                        tnode.set_blending_mode(_blend_from_name(cb_cfg["blend"]), ch)
                    if "opacity" in cb_cfg and hasattr(tnode, "set_opacity"):
                        tnode.set_opacity(float(cb_cfg["opacity"]), ch)

        if "color" in ov and hasattr(tnode, "set_source"):
            r, g, b = ov["color"]
            ch = None if in_mask else _channel_from_name(ov.get("channel", "BaseColor"))
            tnode.set_source(ch, sp_cm.Color(float(r), float(g), float(b), sp_cm.GenericColorSpace.sRGB))

        if "value" in ov and hasattr(tnode, "set_source"):
            v = float(ov["value"])
            ch = None if in_mask else _channel_from_name(ov.get("channel", "Roughness"))
            tnode.set_source(ch, sp_cm.Color(v, v, v, sp_cm.GenericColorSpace.Raw))

        if "channels" in ov and hasattr(tnode, "set_source"):
            _configure_fill_node(tnode, {"channels": ov["channels"]}, anchors, preserve_existing_channels=True)

        if "params" in ov or "inputs" in ov:
            src = None
            if hasattr(tnode, "source_mode"):
                sm = tnode.source_mode
                if sm == sp_src.SourceMode.Material:
                    src = tnode.get_material_source()
                elif sm == sp_src.SourceMode.Split:
                    ch_key = ov.get("channel")
                    if ch_key:
                        src = tnode.get_source(_channel_from_name(ch_key))
                    else:
                        active_ch = list(tnode.active_channels)
                        if active_ch:
                            src = tnode.get_source(active_ch[0])
                else:
                    src = tnode.get_source(None)
            elif hasattr(tnode, "get_source"):
                src = tnode.get_source()
            if src is not None:
                if ov.get("inputs"):
                    _apply_substance_inputs(src, ov["inputs"], anchors)
                if ov.get("params"):
                    _apply_params_to_source(src, ov["params"])

        if "levels" in ov:
            _apply_levels(tnode, ov["levels"], is_mask=in_mask)

        if "add_mask_effects" in ov and hasattr(tnode, "add_mask"):
            if hasattr(tnode, "has_mask") and not tnode.has_mask():
                tnode.add_mask(sp_ls.MaskBackground.Black)
            _apply_effects_stack(tnode, sp_ls.NodeStack.Mask, ov["add_mask_effects"], anchors)

        if "projection" in ov or "tiling" in ov or "scale" in ov or "scale_3d" in ov:
            _apply_projection(tnode, ov)


def _build_layers_in_container(
    parent_ref: Any,
    stack_kind: Optional[sp_ls.NodeStack],
    layers: List[Dict[str, Any]],
    stack_channels: Optional[List[sp_ts.ChannelType]] = None,
    anchors: Optional[Dict[str, Any]] = None,
) -> None:
    if anchors is None:
        anchors = {}
    if stack_channels is None and hasattr(parent_ref, "all_channels"):
        stack_channels = list(parent_ref.all_channels().keys())
    prev_node = None
    for layer_spec in layers:
        ltype = layer_spec["type"]
        pos = _insert_position(parent_ref, stack_kind, prev_node)

        if ltype == "smart_material":
            rid = _resolve_spec_resource(layer_spec, default_usage="smart_material")
            node = sp_ls.insert_smart_material(pos, rid)
            if layer_spec.get("name") and hasattr(node, "set_name"):
                node.set_name(layer_spec["name"])
            if layer_spec.get("overrides"):
                _apply_sublayer_overrides(node, layer_spec["overrides"], anchors)
        elif ltype == "fill":
            node = sp_ls.insert_fill(pos)
            _configure_fill_node(node, layer_spec, anchors)
        elif ltype == "paint":
            node = sp_ls.insert_paint(pos)
            if layer_spec.get("channels") and hasattr(node, "active_channels"):
                node.active_channels = {_channel_from_name(c) for c in layer_spec["channels"]}
        elif ltype == "group":
            node = sp_ls.insert_group(pos)
            _log(f"  Inserted group '{layer_spec.get('name', '')}', default BaseColor blend={node.get_blending_mode(sp_ts.ChannelType.BaseColor)}")
            _build_layers_in_container(
                node,
                sp_ls.NodeStack.Substack,
                layer_spec.get("layers", []),
                stack_channels=stack_channels,
                anchors=anchors,
            )
            _log(f"    group sub_layers count={len(node.sub_layers())}")
        else:
            raise ValueError(f"Unsupported layer type: {ltype}")

        if layer_spec.get("name") and hasattr(node, "set_name") and ltype != "smart_material":
            node.set_name(layer_spec["name"])

        if ltype != "fill":
            target_channels = list(node.active_channels) if hasattr(node, "active_channels") else (stack_channels or [])
            if layer_spec.get("blend") and hasattr(node, "set_blending_mode"):
                bmode = _blend_from_name(layer_spec["blend"])
                for ch in target_channels:
                    try:
                        node.set_blending_mode(bmode, ch)
                    except Exception:
                        pass
            if "opacity" in layer_spec and hasattr(node, "set_opacity"):
                op = float(layer_spec["opacity"])
                for ch in target_channels:
                    try:
                        node.set_opacity(op, ch)
                    except Exception:
                        pass

        if layer_spec.get("content_effects"):
            _apply_effects_stack(node, sp_ls.NodeStack.Content, layer_spec["content_effects"], anchors)

        if layer_spec.get("mask"):
            _apply_mask(node, layer_spec["mask"], anchors)

        prev_node = node


class BatchRunner:
    def __init__(self, spec_path: str, result_path: str) -> None:
        self.spec_path = spec_path
        self.result_path = result_path
        with open(spec_path, "r", encoding="utf-8") as f:
            self.spec: Dict[str, Any] = json.load(f)

        self.result: Dict[str, Any] = {
            "status": "FAIL",
            "spec_path": spec_path,
            "mesh_path": self.spec.get("mesh_path"),
            "spp_path": self.spec.get("spp_path"),
            "export_dir": self.spec.get("export_dir"),
            "texture_sets": [],
            "baked_status": None,
            "exported_textures": {},
            "errors": [],
        }
        self._connections: List[Any] = []
        self._bake_timeout: Optional[QTimer] = None
        self._crawl_polls = 0
        self._done = False

    def start(self) -> None:
        if os.environ.get("SP_HIDE_WINDOW", "0") == "1":
            try:
                for w in QApplication.topLevelWidgets():
                    if w.isVisible():
                        w.showMinimized()
            except Exception:
                pass
        _log("Waiting for shelves to finish crawling...")
        QTimer.singleShot(300, self._poll_shelves)

    def _poll_shelves(self) -> None:
        if self._done:
            return
        try:
            crawling = [s.name() for s in sp_res.Shelves.all() if s.is_crawling()]
            if crawling and self._crawl_polls < 120:
                self._crawl_polls += 1
                if self._crawl_polls % 10 == 0:
                    _log(f"Still crawling shelves: {crawling}")
                QTimer.singleShot(500, self._poll_shelves)
                return
            _log(f"Shelves ready (polls={self._crawl_polls}). Creating project...")
            self._create_project()
        except Exception as exc:
            self._fail(f"Shelf crawl/create failed: {exc}\n{traceback.format_exc()}")

    def _create_project(self) -> None:
        open_spp = self.spec.get("open_spp")
        if open_spp:
            if not Path(open_spp).exists():
                raise FileNotFoundError(f"open_spp does not exist: {open_spp}")
            if sp_project.is_open():
                sp_project.close()
            sp_project.open(str(Path(open_spp)))
            if sp_project.is_in_edition_state():
                self._after_project_ready()
            else:
                cb = lambda _evt: QTimer.singleShot(50, self._after_project_ready)
                sp_event.DISPATCHER.connect_strong(sp_event.ProjectEditionEntered, cb)
                self._connections.append((sp_event.ProjectEditionEntered, cb))
            return

        mesh_path = str(Path(self.spec["mesh_path"]))
        if not Path(mesh_path).exists():
            raise FileNotFoundError(f"Input mesh does not exist: {mesh_path}")

        proj_cfg = self.spec.get("project", {})
        res = int(proj_cfg.get("default_texture_resolution", 2048))
        normal_fmt_name = proj_cfg.get("normal_map_format", "OpenGL")
        normal_fmt = (
            sp_project.NormalMapFormat.DirectX
            if normal_fmt_name.lower() == "directx"
            else sp_project.NormalMapFormat.OpenGL
        )
        tangent_mode = (
            sp_project.TangentSpace.PerVertex
            if proj_cfg.get("tangent_space", "PerFragment").lower() == "pervertex"
            else sp_project.TangentSpace.PerFragment
        )

        if sp_project.is_open():
            sp_project.close()

        settings = sp_project.Settings(
            normal_map_format=normal_fmt,
            tangent_space_mode=tangent_mode,
            default_texture_resolution=res,
            export_path=self.spec.get("export_dir"),
        )
        sp_project.create(mesh_file_path=mesh_path, settings=settings)

        if sp_project.is_in_edition_state():
            self._after_project_ready()
        else:
            cb = lambda _evt: QTimer.singleShot(50, self._after_project_ready)
            sp_event.DISPATCHER.connect_strong(sp_event.ProjectEditionEntered, cb)
            self._connections.append((sp_event.ProjectEditionEntered, cb))

    def _after_project_ready(self) -> None:
        if self._done:
            return
        try:
            all_ts = sp_ts.all_texture_sets()
            ts_names = [ts.name() for ts in all_ts]
            self.result["texture_sets"] = ts_names
            _log(f"Project open. Texture sets: {ts_names}")

            proj_cfg = self.spec.get("project", {})
            res = int(proj_cfg.get("default_texture_resolution", 2048))
            sp_ts.set_resolutions(all_ts, sp_ts.Resolution(res, res))

            _IMPORTED_RESOURCES.clear()
            import_cfg = self.spec.get("import_textures", {})
            for alias, fpath in import_cfg.items():
                _import_external_resource(fpath, usage_hint="texture", alias=alias)

            for item in self.spec.get("import_resources", []):
                _import_external_resource(
                    item["file"],
                    usage_hint=item.get("usage"),
                    alias=item.get("name"),
                )

            if self.spec.get("inspect_resources") or self.spec.get("decompile_spsm"):
                self._run_inspect(all_ts)
                if self.spec.get("inspect_only", True):
                    self.result["status"] = "PASS"
                    self._finish()
                    return

            bake_cfg = self.spec.get("bake", {})
            if bake_cfg.get("enabled", True):
                self._start_baking(all_ts, bake_cfg)
            else:
                self._build_and_export()
        except Exception as exc:
            self._fail(f"Post-create setup failed: {exc}\n{traceback.format_exc()}")

    def _run_inspect(self, all_ts: List[sp_ts.TextureSet]) -> None:
        cfg = self.spec.get("inspect_resources") or {}
        decomp_cfg = self.spec.get("decompile_spsm") or {}
        out_json_path = cfg.get("out_json") or decomp_cfg.get("out_json")
        if not out_json_path:
            raise ValueError("inspect_resources or decompile_spsm requires 'out_json'")
        out_json = Path(out_json_path)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        ts = all_ts[0]
        stack = ts.get_stack()
        report: Dict[str, Any] = {"bakers": {}, "resources": {}, "smart_materials": {}}

        if cfg:
            bp = sp_baking.BakingParameters.from_texture_set(ts)
            for bname, busage in (("Curvature", sp_ts.MeshMapUsage.Curvature), ("AO", sp_ts.MeshMapUsage.AO), ("ID", sp_ts.MeshMapUsage.ID)):
                try:
                    bparams = bp.baker(busage)
                    bentry: Dict[str, Any] = {}
                    for k, prop in bparams.items():
                        info: Dict[str, Any] = {"value": repr(prop.value())}
                        if hasattr(prop, "enum_values"):
                            try:
                                ev = prop.enum_values()
                                if ev:
                                    info["enums"] = ev
                            except Exception:
                                pass
                        bentry[k] = info
                    report["bakers"][bname] = bentry
                except Exception as exc:
                    report["bakers"][bname] = {"error": str(exc)}

        pos_top = sp_ls.InsertPosition.from_textureset_stack(stack)
        paint_probe = sp_ls.insert_paint(pos_top)
        fill_probe = sp_ls.insert_fill(sp_ls.InsertPosition.above_node(paint_probe))
        fill_probe.add_mask(sp_ls.MaskBackground.Black)
        try:
            for item in cfg.get("items", []):
                name = item.get("name") or Path(item["file"]).stem
                usage = item.get("usage", "filter")
                rec: Dict[str, Any] = {"usage": usage}
                if item.get("file"):
                    rec["file"] = item["file"]
                try:
                    rid = _resolve_spec_resource(item, default_usage=usage)
                    rec["resource_id"] = {"context": rid.context, "name": rid.name}
                    src = None
                    if usage == "filter":
                        fx = sp_ls.insert_filter_effect(sp_ls.InsertPosition.inside_node(paint_probe, sp_ls.NodeStack.Content), rid)
                        src = fx.get_source()
                    elif usage == "generator":
                        fx = sp_ls.insert_generator_effect(sp_ls.InsertPosition.inside_node(paint_probe, sp_ls.NodeStack.Content), rid)
                        src = fx.get_source()
                    elif usage == "procedural":
                        mfx = sp_ls.insert_fill(sp_ls.InsertPosition.inside_node(fill_probe, sp_ls.NodeStack.Mask))
                        src = mfx.set_source(None, rid)
                    elif usage == "material":
                        src = fill_probe.set_material_source(rid)
                    if src is not None:
                        rec.update(_dump_source_info(src))
                except Exception as exc:
                    rec["error"] = f"{exc}\n{traceback.format_exc()}"
                report["resources"][name] = rec

            for item in decomp_cfg.get("items", []):
                key = item.get("name") or (Path(item["file"]).stem if item.get("file") else item["resource"])
                spsm_rec: Dict[str, Any] = {}
                if item.get("file"):
                    spsm_rec["file"] = item["file"]
                sm_node = None
                try:
                    rid = _resolve_spec_resource(item, default_usage="smart_material")
                    spsm_rec["resource_id"] = {"context": rid.context, "name": rid.name}
                    sm_node = sp_ls.insert_smart_material(sp_ls.InsertPosition.above_node(fill_probe), rid)
                    spsm_rec["tree"] = _dump_node_tree(sm_node, is_mask_stack=False)
                except Exception as exc:
                    spsm_rec["error"] = f"{exc}\n{traceback.format_exc()}"
                finally:
                    if sm_node is not None:
                        try:
                            sp_ls.delete_node(sm_node)
                        except Exception:
                            pass
                report["smart_materials"][key] = spsm_rec
        finally:
            try:
                sp_ls.delete_node(fill_probe)
                sp_ls.delete_node(paint_probe)
            except Exception:
                pass

        out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
        _log(f"Wrote resource introspection/decompile report to {out_json}")

    def _start_baking(self, all_ts: List[sp_ts.TextureSet], bake_cfg: Dict[str, Any]) -> None:
        bake_res = int(bake_cfg.get("resolution", 2048))
        res_pow2_log = {256: 8, 512: 9, 1024: 10, 2048: 11, 4096: 12}.get(bake_res, 11)
        bakers_list = bake_cfg.get(
            "maps",
            ["Normal", "WorldSpaceNormal", "AO", "Curvature", "Position", "Thickness"],
        )
        enabled_bakers = [_mesh_map_from_name(m) for m in bakers_list]
        hp_path = bake_cfg.get("highpoly_mesh")
        cage_path = bake_cfg.get("cage_mesh")
        use_cage = bool(bake_cfg.get("use_cage", False)) and bool(cage_path)
        use_low_as_high = bool(bake_cfg.get("use_low_poly_as_high_poly", hp_path is None))
        match_by_name = bool(bake_cfg.get("match_by_name", False))
        aa_label = str(bake_cfg.get("antialiasing", ""))
        id_source_label = str(bake_cfg.get("id_color_source", "Vertex Color"))

        if hp_path and not Path(hp_path).exists():
            raise FileNotFoundError(f"High-poly bake mesh not found: {hp_path}")
        if use_cage and not Path(cage_path).exists():
            raise FileNotFoundError(f"Cage bake mesh not found: {cage_path}")

        hp_url = QUrl.fromLocalFile(str(Path(hp_path).resolve())).toString() if hp_path else None
        cage_url = QUrl.fromLocalFile(str(Path(cage_path).resolve())).toString() if use_cage else None

        for idx, ts in enumerate(all_ts):
            bp = sp_baking.BakingParameters.from_texture_set(ts)
            bp.set_textureset_enabled(True)
            bp.set_enabled_bakers(enabled_bakers)
            try:
                bp.set_curvature_method(sp_baking.CurvatureMethod.FromMesh)
            except Exception:
                pass

            common = bp.common()
            if idx == 0:
                _log(f"Baking common keys sample: {sorted(common.keys())}")
                if hp_url:
                    _log(f"HP Bake Mode: HipolyMesh={hp_url} LowAsHigh={use_low_as_high} MatchByName={match_by_name}")

            updates: Dict[Any, Any] = {}
            for k, prop in common.items():
                kl = k.lower()
                if kl in ("lowashigh", "uselowpolyashighpoly", "use_low_poly_as_high_poly"):
                    updates[prop] = use_low_as_high
                elif kl == "hipolymesh" and hp_url:
                    updates[prop] = hp_url
                elif kl == "cagemesh" and cage_url:
                    updates[prop] = cage_url
                elif kl == "usecage":
                    updates[prop] = use_cage
                elif kl == "lowpolysuffix" and "low_suffix" in bake_cfg:
                    updates[prop] = str(bake_cfg["low_suffix"])
                elif kl == "hipolysuffix" and "high_suffix" in bake_cfg:
                    updates[prop] = str(bake_cfg["high_suffix"])
                elif kl == "maxheight" and "max_frontal_distance" in bake_cfg:
                    updates[prop] = float(bake_cfg["max_frontal_distance"])
                elif kl == "maxdepth" and "max_rear_distance" in bake_cfg:
                    updates[prop] = float(bake_cfg["max_rear_distance"])
                elif kl == "filtermethod" and match_by_name:
                    ev = _find_enum_value(prop, "by mesh name", "match by mesh name", "name")
                    if idx == 0:
                        _log(f"  FilterMethod enums={prop.enum_values()} -> selected={ev}")
                    if ev is not None:
                        updates[prop] = ev
                elif kl in ("outputsize", "output_size"):
                    updates[prop] = (res_pow2_log, res_pow2_log)
                elif kl == "subsampling" and aa_label:
                    ev = _find_enum_value(prop, aa_label, "supersampling 16x", "supersampling 4x", "4x")
                    if idx == 0:
                        _log(f"  SubSampling enums={prop.enum_values()} -> selected={ev}")
                    if ev is not None:
                        updates[prop] = ev

            if sp_ts.MeshMapUsage.ID in enabled_bakers:
                try:
                    id_params = bp.baker(sp_ts.MeshMapUsage.ID)
                    if idx == 0:
                        _log(f"  ID baker keys={sorted(id_params.keys())}")
                    for ik, iprop in id_params.items():
                        if "colorsource" in ik.lower():
                            ev = _find_enum_value(iprop, id_source_label, "vertex color", "vertex")
                            if idx == 0:
                                _log(f"  ID ColorSource enums={iprop.enum_values()} -> selected={ev}")
                            if ev is not None:
                                updates[iprop] = ev
                except Exception as exc:
                    _log(f"  ID baker parameter note: {exc}")

            for baker_cfg_key, map_usage, bname in (
                ("curvature_params", sp_ts.MeshMapUsage.Curvature, "Curvature"),
                ("ao_params", sp_ts.MeshMapUsage.AO, "AO"),
            ):
                b_overrides = bake_cfg.get(baker_cfg_key)
                if b_overrides and map_usage in enabled_bakers:
                    try:
                        b_params = bp.baker(map_usage)
                        b_by_norm = {_norm_key(bk): bk for bk in b_params.keys()}
                        for ok, ov in b_overrides.items():
                            bk = ok if ok in b_params else b_by_norm.get(_norm_key(ok))
                            if bk is None:
                                if idx == 0:
                                    _log(f"  Skipped unknown {bname} baker param '{ok}'; available={sorted(b_params.keys())}")
                                continue
                            bprop = b_params[bk]
                            if isinstance(ov, str) and hasattr(bprop, "enum_values"):
                                ev = _find_enum_value(bprop, ov)
                                if ev is not None:
                                    updates[bprop] = ev
                            else:
                                updates[bprop] = ov
                    except Exception as exc:
                        _log(f"  {bname} baker parameter warning: {exc}")

            if updates:
                sp_baking.BakingParameters.set(updates)

        def _on_bake_ended(evt: sp_event.BakingProcessEnded) -> None:
            if self._bake_timeout is not None:
                self._bake_timeout.stop()
            _log(f"Baking ended with status={evt.status}")
            self.result["baked_status"] = str(evt.status)
            if evt.status != sp_baking.BakingStatus.Success:
                self._fail(f"Baking failed with status={evt.status}")
                return
            QTimer.singleShot(100, self._build_and_export)

        sp_event.DISPATCHER.connect_strong(sp_event.BakingProcessEnded, _on_bake_ended)
        self._connections.append((sp_event.BakingProcessEnded, _on_bake_ended))

        self._bake_timeout = QTimer()
        self._bake_timeout.setSingleShot(True)
        self._bake_timeout.timeout.connect(lambda: self._fail("Baking timed out after 300s"))
        self._bake_timeout.start(300_000)

        _log("Launching bake_selected_textures_async()...")
        sp_baking.bake_selected_textures_async()

    def _build_and_export(self) -> None:
        if self._done:
            return
        try:
            ts_specs: Dict[str, Any] = self.spec.get("texture_sets", {})
            all_ts = {ts.name(): ts for ts in sp_ts.all_texture_sets()}

            for ts_name, ts_cfg in ts_specs.items():
                if ts_name not in all_ts:
                    raise KeyError(f"Texture Set '{ts_name}' not found in mesh; available={list(all_ts.keys())}")
                ts = all_ts[ts_name]
                if "resolution" in ts_cfg:
                    r = int(ts_cfg["resolution"])
                    ts.set_resolution(sp_ts.Resolution(r, r))
                stack = ts.get_stack()
                if ts_cfg.get("clear_default_layers", True):
                    for existing in list(sp_ls.get_root_layer_nodes(stack)):
                        sp_ls.delete_node(existing)
                _log(f"Building layer stack for TextureSet '{ts_name}'...")
                _build_layers_in_container(stack, None, ts_cfg.get("layers", []))

            _log(f"Built all layer stacks. is_busy={sp_project.is_busy()}, waiting for engine idle before save/export...")
            sp_project.execute_when_not_busy(lambda: QTimer.singleShot(250, lambda: self._save_and_export(all_ts)))
        except Exception as exc:
            self._fail(f"Layer build failed: {exc}\n{traceback.format_exc()}")

    def _save_and_export(self, all_ts: Dict[str, sp_ts.TextureSet]) -> None:
        if self._done:
            return
        try:
            _log(f"Engine idle (is_busy={sp_project.is_busy()}). Proceeding to save/export...")
            spp_path = self.spec.get("spp_path")
            if spp_path:
                Path(spp_path).parent.mkdir(parents=True, exist_ok=True)
                _log(f"Saving project to {spp_path}...")
                sp_project.save_as(str(spp_path), sp_project.ProjectSaveMode.Full)

            exp_cfg = self.spec.get("export", {})
            export_dir = str(Path(self.spec["export_dir"]))
            Path(export_dir).mkdir(parents=True, exist_ok=True)

            preset_name = exp_cfg.get("preset", "PBR Metallic Roughness")
            preset_ctx = exp_cfg.get("preset_context", "starter_assets")
            preset_url = sp_res.ResourceID(context=preset_ctx, name=preset_name).url()
            file_fmt = exp_cfg.get("file_format", "png")
            bit_depth = str(exp_cfg.get("bit_depth", "8"))
            padding = exp_cfg.get("padding", "infinite")
            if padding == "dilationInfinite":
                padding = "infinite"

            export_list = [{"rootPath": ts_name} for ts_name in all_ts.keys()]
            json_config = {
                "exportShaderParams": False,
                "exportPath": export_dir,
                "defaultExportPreset": preset_url,
                "exportList": export_list,
                "exportParameters": [
                    {
                        "parameters": {
                            "fileFormat": file_fmt,
                            "bitDepth": bit_depth,
                            "dithering": True,
                            "paddingAlgorithm": padding,
                        }
                    }
                ],
            }

            _log(f"Exporting textures to {export_dir} using preset '{preset_name}'...")
            exp_res = sp_export.export_project_textures(json_config)
            if exp_res.status != sp_export.ExportStatus.Success:
                raise RuntimeError(f"Export failed: status={exp_res.status} message={exp_res.message}")

            self.result["exported_textures"] = {
                f"{k[0]}/{k[1]}" if isinstance(k, tuple) else str(k): v
                for k, v in exp_res.textures.items()
            }

            if exp_cfg.get("export_mesh_maps", False):
                mm_dir = Path(export_dir) / "mesh_maps"
                mm_dir.mkdir(parents=True, exist_ok=True)
                mm_url = sp_res.ResourceID(context="starter_assets", name="Mesh Maps").url()
                mm_cfg = {
                    "exportShaderParams": False,
                    "exportPath": str(mm_dir),
                    "defaultExportPreset": mm_url,
                    "exportList": export_list,
                    "exportParameters": [
                        {
                            "parameters": {
                                "fileFormat": "png",
                                "bitDepth": "8",
                                "dithering": True,
                                "paddingAlgorithm": padding,
                            }
                        }
                    ],
                }
                _log(f"Exporting baked Mesh Maps to {mm_dir}...")
                mm_res = sp_export.export_project_textures(mm_cfg)
                if mm_res.status == sp_export.ExportStatus.Success:
                    self.result["exported_mesh_maps"] = {
                        f"{k[0]}/{k[1]}" if isinstance(k, tuple) else str(k): v
                        for k, v in mm_res.textures.items()
                    }
                else:
                    _log(f"  Mesh Maps export warning: {mm_res.message}")

            self.result["status"] = "PASS"
            self._finish()
        except Exception as exc:
            self._fail(f"Layer build/save/export failed: {exc}\n{traceback.format_exc()}")

    def _fail(self, msg: str) -> None:
        _log(f"ERROR: {msg}")
        self.result["status"] = "FAIL"
        self.result["errors"].append(msg)
        self._finish()

    def _finish(self) -> None:
        if self._done:
            return
        self._done = True
        try:
            Path(self.result_path).parent.mkdir(parents=True, exist_ok=True)
            with open(self.result_path, "w", encoding="utf-8") as f:
                json.dump(self.result, f, indent=2)
        except Exception as exc:
            _log(f"Failed to write result JSON: {exc}")
        if self.spec.get("inspect_only") or self.result.get("status") == "FAIL":
            QTimer.singleShot(150, lambda: os._exit(0 if self.result.get("status") == "PASS" else 1))
            return
        try:
            if sp_project.is_open():
                sp_project.close()
        except Exception:
            pass
        QTimer.singleShot(250, sp_app.close)


def start_plugin() -> None:
    global _RUNNER, _LOG_FILE
    spec_path = os.environ.get("SP_BATCH_SPEC")
    result_path = os.environ.get("SP_BATCH_RESULT")
    if not spec_path:
        return
    if not result_path:
        result_path = str(Path(spec_path).with_name("job_result.json"))
    _LOG_FILE = Path(result_path).with_name("batch_runner.log")
    _LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    _LOG_FILE.write_text("", encoding="utf-8")
    _log(f"Starting batch job: spec={spec_path}, result={result_path}")
    _RUNNER = BatchRunner(spec_path, result_path)
    _RUNNER.start()


def close_plugin() -> None:
    global _RUNNER
    _RUNNER = None
