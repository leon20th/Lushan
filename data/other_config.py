#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""其他配置（应用级）：GPU 选择，持久化到 Lushan/.user_data/other_config.json。

- "auto"（默认）：沿用 env_setting.pick_device() 自动选卡（显存最大者）。
- "GPU-<uuid>"：指定物理卡。持久化用 UUID 而非序号——本机 torch 与 nvidia-smi
  的 GPU 枚举顺序相反（torch cuda:0=5070Ti / cuda:1=3070Ti；nvidia-smi #0=3070Ti /
  #1=5070Ti），序号随驱动/可见集漂移，UUID 稳定。
  · 进程内推理（更新实盘 / 训练页模型）：解析为该卡在当前 torch 枚举下的 cuda:N；
  · 子进程（更新行情数据等）：注入 CUDA_VISIBLE_DEVICES=GPU-<uuid>，子进程内唯一可见卡。
"""
import json
import os
from pathlib import Path
from typing import Optional

from env_setting import ROOT
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.other_config")

OTHER_CONFIG_FILE = Path(ROOT) / "Lushan" / ".user_data" / "other_config.json"
GPU_AUTO = "auto"


def load_other_config() -> dict:
    try:
        data = json.loads(OTHER_CONFIG_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_other_config(cfg: dict) -> None:
    OTHER_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = OTHER_CONFIG_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, OTHER_CONFIG_FILE)


def gpu_choice() -> str:
    """当前配置的 GPU 选择：'auto' 或 'GPU-<uuid>'。"""
    val = str(load_other_config().get("gpu") or GPU_AUTO).strip()
    return val or GPU_AUTO


def set_gpu_choice(choice: str) -> None:
    cfg = load_other_config()
    cfg["gpu"] = str(choice or GPU_AUTO).strip() or GPU_AUTO
    save_other_config(cfg)


def _norm_uuid(value) -> str:
    s = str(value or "").strip()
    if not s:
        return ""
    if s.upper().startswith("GPU-"):
        s = s[4:]
    return f"GPU-{s.lower()}"


def list_gpus() -> list[dict]:
    """当前可见 CUDA GPU（torch 枚举序）：index/name/total_gb/uuid/device。"""
    try:
        import torch
    except Exception:
        return []
    try:
        if not torch.cuda.is_available():
            return []
    except Exception:
        return []
    out = []
    for i in range(torch.cuda.device_count()):
        try:
            p = torch.cuda.get_device_properties(i)
        except Exception:
            continue
        out.append({
            "index": i,
            "name": str(getattr(p, "name", f"cuda:{i}")),
            "total_gb": float(getattr(p, "total_memory", 0)) / (1024 ** 3),
            "uuid": _norm_uuid(getattr(p, "uuid", "")),
            "device": f"cuda:{i}",
        })
    return out


def _find_gpu(choice: str) -> Optional[dict]:
    if not choice or choice == GPU_AUTO:
        return None
    want = _norm_uuid(choice)
    for g in list_gpus():
        if g["uuid"].lower() == want.lower():
            return g
    return None


def auto_label() -> str:
    gpus = list_gpus()
    if not gpus:
        return "自动（未检测到可用 CUDA GPU，使用默认设备）"
    best = max(gpus, key=lambda g: g["total_gb"])
    return f"自动（默认：{best['name']}，{best['device']}）"


def describe_choice(choice: Optional[str] = None) -> str:
    """配置值 → 人类可读标签（UI/日志）。"""
    choice = gpu_choice() if choice is None else choice
    if not choice or choice == GPU_AUTO:
        return auto_label()
    g = _find_gpu(choice)
    if g is None:
        return f"自动（原选择 GPU 不可用：{choice}）"
    return f"{g['name']}（{g['device']}，{g['total_gb']:.1f} GB）"


def gpu_options() -> list[dict]:
    """「其他配置」弹窗选项：[{value,label}, ...]（auto + 每张可见卡）。"""
    opts = [{"value": GPU_AUTO, "label": auto_label()}]
    for g in list_gpus():
        opts.append({
            "value": g["uuid"],
            "label": f"{g['name']}（{g['device']}，{g['total_gb']:.1f} GB）",
        })
    return opts


def resolve_inference_device(choice: Optional[str] = None) -> Optional[str]:
    """配置 → MachineAssistant 用 device（None=auto，让 pick_device 决定）。

    指定卡不在当前可见 GPU 列表（换机/GPU 被隐藏）时告警并回退 auto（None）。
    """
    choice = gpu_choice() if choice is None else choice
    if not choice or choice == GPU_AUTO:
        return None
    g = _find_gpu(choice)
    if g is None:
        logger.warning("指定的 GPU 不可用（%s）→ 回退自动选择", choice)
        return None
    return g["device"]


def subprocess_gpu_env(choice: Optional[str] = None) -> dict:
    """子进程环境变量：指定卡 → CUDA_VISIBLE_DEVICES=GPU-<uuid>；auto → {}。"""
    choice = gpu_choice() if choice is None else choice
    if not choice or choice == GPU_AUTO:
        return {}
    g = _find_gpu(choice)
    if g is None:
        logger.warning("指定的 GPU 不可用（%s）→ 子进程不限定 GPU", choice)
        return {}
    return {"CUDA_VISIBLE_DEVICES": g["uuid"]}


def device_label(dev: str) -> str:
    """cuda:N → 'GPU 名（cuda:N）'，用于界面提示。"""
    dev = str(dev or "")
    for g in list_gpus():
        if g["device"] == dev:
            return f"{g['name']}（{dev}）"
    return dev
