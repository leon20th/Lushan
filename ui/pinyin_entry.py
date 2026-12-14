#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Inline pinyin→Chinese input widget for Tkinter.

A drop-in replacement for ``tk.Entry``.  Type pinyin letters, see
Chinese candidates instantly below the input field.  Uses pypinyin
for character-level lookup and jieba for phrase-level matching.

Keys:
    Space       → insert 1st candidate on current page
    1‑9         → insert Nth candidate on current page
    Tab / ↓     → next page of candidates
    Shift+Tab/↑ → previous page of candidates
    Enter       → commit raw pinyin (or select highlighted candidate)
    Escape      → cancel pinyin buffer
    Backspace   → delete last pinyin letter / last Chinese char

Usage::

    from pinyin_entry import PinyinEntry
    e = PinyinEntry(root, width=30)
    e.pack()
    print(e.get())
"""

from __future__ import annotations

import threading
import tkinter as tk
from collections import defaultdict
from typing import Dict, List, Tuple

# ======================================================================
# 1.  Character frequency ranking (lazy, from jieba word frequencies)
# ======================================================================
_CHAR_FREQ_RANK: Dict[str, int] | None = None

_BUILD_LOCK = threading.RLock()   # 索引构建锁（后台预热与前台首用串行化；可重入）


def _serialized(fn):
    """给惰性索引构建函数加构建锁（缓存命中路径开销可忽略）。"""

    def wrapper(*args, **kwargs):
        with _BUILD_LOCK:
            return fn(*args, **kwargs)

    return wrapper


@_serialized
def _char_freq_rank() -> Dict[str, int]:
    """Return ``{char: rank}`` where rank 0 = most frequent CJK character.

    Derived from jieba's word-frequency dictionary — sums word frequencies
    for each CJK character.  ~0.3 s on first call, cached afterwards.
    """
    global _CHAR_FREQ_RANK
    if _CHAR_FREQ_RANK is not None:
        return _CHAR_FREQ_RANK

    import jieba
    jieba.initialize()

    char_freq: Dict[str, int] = defaultdict(int)
    for word, freq in jieba.dt.FREQ.items():
        for ch in word:
            if 0x4E00 <= ord(ch) <= 0x9FFF:
                char_freq[ch] += freq

    sorted_chars = sorted(char_freq.items(), key=lambda x: -x[1])
    _CHAR_FREQ_RANK = {ch: i for i, (ch, _) in enumerate(sorted_chars)}
    return _CHAR_FREQ_RANK


# ======================================================================
# 2.  Pinyin segmentation + reverse index (lazy, from pypinyin)
# ======================================================================
_VALID_SYLLABLES: set[str] = {
    "a", "ai", "an", "ang", "ao",
    "ba", "bai", "ban", "bang", "bao", "bei", "ben", "beng", "bi", "bian",
    "biao", "bie", "bin", "bing", "bo", "bu",
    "ca", "cai", "can", "cang", "cao", "ce", "cen", "ceng", "cha", "chai",
    "chan", "chang", "chao", "che", "chen", "cheng", "chi", "chong", "chou",
    "chu", "chua", "chuai", "chuan", "chuang", "chui", "chun", "chuo", "ci",
    "cong", "cou", "cu", "cuan", "cui", "cun", "cuo",
    "da", "dai", "dan", "dang", "dao", "de", "dei", "den", "deng", "di",
    "dian", "diao", "die", "ding", "diu", "dong", "dou", "du", "duan", "dui",
    "dun", "duo",
    "e", "ei", "en", "eng", "er",
    "fa", "fan", "fang", "fei", "fen", "feng", "fo", "fou", "fu",
    "ga", "gai", "gan", "gang", "gao", "ge", "gei", "gen", "geng", "gong",
    "gou", "gu", "gua", "guai", "guan", "guang", "gui", "gun", "guo",
    "ha", "hai", "han", "hang", "hao", "he", "hei", "hen", "heng", "hong",
    "hou", "hu", "hua", "huai", "huan", "huang", "hui", "hun", "huo",
    "ji", "jia", "jian", "jiang", "jiao", "jie", "jin", "jing", "jiong",
    "jiu", "ju", "juan", "jue", "jun",
    "ka", "kai", "kan", "kang", "kao", "ke", "ken", "keng", "kong", "kou",
    "ku", "kua", "kuai", "kuan", "kuang", "kui", "kun", "kuo",
    "la", "lai", "lan", "lang", "lao", "le", "lei", "leng", "li", "lia",
    "lian", "liang", "liao", "lie", "lin", "ling", "liu", "long", "lou",
    "lu", "luan", "lun", "luo", "lv", "lve",
    "ma", "mai", "man", "mang", "mao", "me", "mei", "men", "meng", "mi",
    "mian", "miao", "mie", "min", "ming", "miu", "mo", "mou", "mu",
    "na", "nai", "nan", "nang", "nao", "ne", "nei", "nen", "neng", "ni",
    "nian", "niang", "niao", "nie", "nin", "ning", "niu", "nong", "nou",
    "nu", "nuan", "nuo", "nv", "nve",
    "o", "ou",
    "pa", "pai", "pan", "pang", "pao", "pei", "pen", "peng", "pi", "pian",
    "piao", "pie", "pin", "ping", "po", "pou", "pu",
    "qi", "qia", "qian", "qiang", "qiao", "qie", "qin", "qing", "qiong",
    "qiu", "qu", "quan", "que", "qun",
    "ran", "rang", "rao", "re", "ren", "reng", "ri", "rong", "rou", "ru",
    "ruan", "rui", "run", "ruo",
    "sa", "sai", "san", "sang", "sao", "se", "sen", "seng", "sha", "shai",
    "shan", "shang", "shao", "she", "shei", "shen", "sheng", "shi", "shou",
    "shu", "shua", "shuai", "shuan", "shuang", "shui", "shun", "shuo", "si",
    "song", "sou", "su", "suan", "sui", "sun", "suo",
    "ta", "tai", "tan", "tang", "tao", "te", "tei", "teng", "ti", "tian",
    "tiao", "tie", "ting", "tong", "tou", "tu", "tuan", "tui", "tun", "tuo",
    "wa", "wai", "wan", "wang", "wei", "wen", "weng", "wo", "wu",
    "xi", "xia", "xian", "xiang", "xiao", "xie", "xin", "xing", "xiong",
    "xiu", "xu", "xuan", "xue", "xun",
    "ya", "yan", "yang", "yao", "ye", "yi", "yin", "ying", "yo", "yong",
    "you", "yu", "yuan", "yue", "yun",
    "za", "zai", "zan", "zang", "zao", "ze", "zei", "zen", "zeng", "zha",
    "zhai", "zhan", "zhang", "zhao", "zhe", "zhei", "zhen", "zheng", "zhi",
    "zhong", "zhou", "zhu", "zhua", "zhuai", "zhuan", "zhuang", "zhui",
    "zhun", "zhuo", "zi", "zong", "zou", "zu", "zuan", "zui", "zun", "zuo",
}

# Tone-mark stripping table.
_TONE_MARKS: Dict[str, Tuple[str, int]] = {
    "\u0101": ("a", 1), "\u0113": ("e", 1), "\u012b": ("i", 1),
    "\u014d": ("o", 1), "\u016b": ("u", 1), "\u01d6": ("\u00fc", 1),
    "\u0144": ("n", 1), "\u1e3f": ("m", 1),
    "\u00e1": ("a", 2), "\u00e9": ("e", 2), "\u00ed": ("i", 2),
    "\u00f3": ("o", 2), "\u00fa": ("u", 2), "\u01d8": ("\u00fc", 2),
    "\u01ce": ("a", 3), "\u011b": ("e", 3), "\u01d0": ("i", 3),
    "\u01d2": ("o", 3), "\u01d4": ("u", 3), "\u01da": ("\u00fc", 3),
    "\u0148": ("n", 3),
    "\u00e0": ("a", 4), "\u00e8": ("e", 4), "\u00ec": ("i", 4),
    "\u00f2": ("o", 4), "\u00f9": ("u", 4), "\u01dc": ("\u00fc", 4),
    "\u01f9": ("n", 4),
}


def _strip_tone(pinyin: str) -> Tuple[str, int]:
    for i, ch in enumerate(pinyin):
        if ch in _TONE_MARKS:
            base_vowel, tone = _TONE_MARKS[ch]
            base = pinyin[:i] + base_vowel + pinyin[i + 1:]
            base = base.replace("u:", "\u00fc").replace("v", "\u00fc")
            return base, tone
    return pinyin, 5


def _segment_pinyin(raw: str) -> List[str] | None:
    if not raw:
        return []
    segments: List[str] = []
    pos, n = 0, len(raw)
    while pos < n:
        best = ""
        for end in range(min(pos + 6, n), pos, -1):
            cand = raw[pos:end]
            if cand in _VALID_SYLLABLES:
                best = cand
                break
        if not best:
            return None
        segments.append(best)
        pos += len(best)
    return segments


def _prefix_syllables(prefix: str) -> List[str]:
    """Return all valid syllables that start with *prefix*."""
    return sorted(s for s in _VALID_SYLLABLES if s.startswith(prefix))


# ---- lazy reverse index ----
# Maps pinyin (no tone) → [(char, tone, tier), …] sorted by weighted freq.
# Tier: 0=first pypinyin reading, 1=second, 2=third+.
_reverse_index: Dict[str, List[Tuple[str, int, int]]] | None = None


@_serialized
def _ensure_index() -> Dict[str, List[Tuple[str, int, int]]]:
    """Build pinyin→character reverse index from pypinyin's dictionary.

    Each character appears under *all* its pinyin readings.  Entries are
    sorted by ``freq_rank × (tier×4 + 1)`` — common secondary readings
    (e.g. 长=cháng) still rank high, while obscure readings (e.g. 活=guō)
    get a proportional penalty.
    """
    global _reverse_index
    if _reverse_index is not None:
        return _reverse_index

    import pypinyin

    idx: Dict[str, List[Tuple[str, int, int]]] = {}
    for cp, pinyins in pypinyin.pinyin_dict.pinyin_dict.items():
        char = chr(cp)
        readings = pinyins.split(",")
        for i, py in enumerate(readings):
            base, tone = _strip_tone(py)
            # Tier: 0=primary, 1=secondary (still common), 2+=obscure.
            tier = min(i, 2)
            idx.setdefault(base, []).append((char, tone, tier))

    # Sort + deduplicate.
    # Hybrid penalty:  tier × (500 + freq_rank × 2).
    # - Common chars (low freq_rank) with obscure readings (tier≥1)
    #   get pushed further back (不/fū → ~508 vs 夫/fū=100).
    # - Moderately-common alternate readings (长/cháng → ~640)
    #   still appear within the first few pages.
    # Drop Extension A / Supplementary Ideographic Plane chars.
    freq_rank = _char_freq_rank()
    for base in idx:
        entries = idx[base]
        seen: set[str] = set()
        deduped: List[Tuple[str, int, int]] = []
        for ch, t, tier in sorted(entries, key=lambda x: (
            x[2] * (500 + freq_rank.get(x[0], 99999) * 2) + freq_rank.get(x[0], 99999),
            ord(x[0]),
        )):
            cp = ord(ch)
            if 0x4E00 <= cp <= 0x9FFF:
                pass
            elif 0xF900 <= cp <= 0xFAFF:
                pass
            else:
                continue
            if ch not in seen:
                seen.add(ch)
                deduped.append((ch, t, tier))
        idx[base] = deduped

    _reverse_index = idx
    return idx


def _lookup_candidates(syllable: str) -> List[str]:
    key = syllable.replace("lv", "l\u00fc").replace("nv", "n\u00fc").replace("u:", "\u00fc")
    idx = _ensure_index()
    entries = idx.get(key, [])
    return [c for c, _, _ in entries]


def _lookup_phrases(pinyin_joined: str) -> List[Tuple[str, int]]:
    """Return [(phrase, score), …] sorted best-first.

    Merges pypinyin's built-in phrases_dict with a jieba-derived
    reverse index (which carries real corpus-frequency scores).
    """
    results: Dict[str, int] = {}

    # --- pypinyin built-in ---
    try:
        import pypinyin
        pd = pypinyin.phrases_dict.phrases_dict
        for phrase, pinyin_lists in pd.items():
            parts: List[str] = []
            for parts_list in pinyin_lists:
                b, _ = _strip_tone(parts_list[0])
                parts.append(b.replace("\u00fc", "v"))
            if "".join(parts) == pinyin_joined:
                if phrase not in results:
                    results[phrase] = 0
    except ImportError:
        pass

    # --- jieba-derived (with real frequency) ---
    jieba_idx = _ensure_jieba_index()
    for phrase, freq in jieba_idx.get(pinyin_joined, []):
        # jieba score dominates; merge with pypinyin if phrase already seen.
        results[phrase] = max(results.get(phrase, 0), freq)

    # Sort: higher score first, then longer phrases, then alphabetical.
    sorted_items = sorted(
        results.items(),
        key=lambda x: (-x[1], -len(x[0]), x[0]),
    )
    return sorted_items


# ---- jieba lazy reverse index ----
_JIEBA_REVERSE: Dict[str, List[Tuple[str, int]]] | None = None
_SORTED_JIEBA_WORDS: List[Tuple[str, int]] | None = None


@_serialized
def _ensure_jieba_index() -> Dict[str, List[Tuple[str, int]]]:
    """Build a pinyin→[(word, frequency), …] index from jieba's dictionary.

    Covers the top 50 000 words (2‑4 characters).  ~0.8 s on first use.
    Expects jieba to already be initialised (by ``_char_freq_rank``).
    """
    global _JIEBA_REVERSE, _SORTED_JIEBA_WORDS
    if _JIEBA_REVERSE is not None:
        return _JIEBA_REVERSE

    import jieba
    import pypinyin

    if _SORTED_JIEBA_WORDS is None:
        _SORTED_JIEBA_WORDS = sorted(jieba.dt.FREQ.items(), key=lambda x: -x[1])
    top = [(w, f) for w, f in _SORTED_JIEBA_WORDS[:50000] if 2 <= len(w) <= 4]

    rev: Dict[str, List[Tuple[str, int]]] = defaultdict(list)
    for word, freq in top:
        try:
            py_list = pypinyin.pinyin(
                word, style=pypinyin.Style.NORMAL, errors="ignore"
            )
            key = "".join(p[0] for p in py_list if p[0])
            if key:
                rev[key].append((word, freq))
        except Exception:
            pass

    for k in rev:
        rev[k].sort(key=lambda x: -x[1])

    _JIEBA_REVERSE = dict(rev)
    return _JIEBA_REVERSE


# ======================================================================
# Preload all indexes at import time (~1.5 s) so the first keystroke is instant.
# ======================================================================
_PRELOAD_GATE = threading.Event()      # 启动画面撤除后放行（不抢启动期 GIL）


def _preload():
    # 构建全程是纯 Python 循环（jieba 前缀词典 + 两套索引，实测 ~2.0s），与启动
    # 建界面的主线程争 GIL 会把启动拖慢 ~4s ⇒ 冷启动就把线程挂起，等
    # 宿主在启动画面撤除瞬间 release_preload()；既不抢启动，也远早于用户首次输入。
    _PRELOAD_GATE.wait(timeout=120.0)
    import sys
    old = sys.getswitchinterval()
    sys.setswitchinterval(0.0005)   # 撤罩瞬间主线程仍在收尾：给细时间片
    try:
        _char_freq_rank()
        _ensure_index()
        _ensure_jieba_index()
    finally:
        sys.setswitchinterval(old)


def release_preload():
    """放行预载线程（启动画面撤除后调用；幂等）。"""
    _PRELOAD_GATE.set()


_PRELOAD_STARTED = False


def start_preload_thread():
    """启动后台索引预热（幂等；建议冷启动即调用）。

    2026-12-14 用户令：必须在冷启动时挂起后台预载，不能等首次输入才建（+15s
    延迟也取消）。线程在 _PRELOAD_GATE 上等待，宿主在启动画面撤除后调
    release_preload() 立即开始构建（~2s 完成，远早于首次输入）。
    首次输入若赶在预热前，前台会在 _BUILD_LOCK 上等待并自行构建（只慢一次）。
    """
    global _PRELOAD_STARTED
    if _PRELOAD_STARTED:
        return
    _PRELOAD_STARTED = True
    threading.Thread(target=_preload, name="pinyin-preload", daemon=True).start()
# 3.  PinyinEntry widget
# ======================================================================
class PinyinEntry(tk.Frame):
    """Inline Chinese pinyin input widget.

    ┌──────────────────────────────────┐
    │  你好shi jie                     │  ← combined: committed + buffer
    │  [世界] [是] [时] [十] [事] ...  │  ← candidate row (clickable)
    └──────────────────────────────────┘

    - Type pinyin → candidates update in real time.
    - Space / click → insert 1st candidate.
    - Digits 1‑9  → insert Nth candidate.
    - Escape      → cancel pinyin buffer (keep committed text).
    - Enter       → commit raw pinyin as English.
    - Backspace   → delete last letter of buffer; if buffer empty,
                    delete last Chinese character.
    """

    _CAND_FONT = ("Microsoft YaHei", 13)
    _CAND_PADX = 8
    _CAND_PADY = 2
    _MAX_CAND_PER_PAGE = 10

    # Default dark-mode candidate colours (overridden by theme at runtime)
    _CAND_BG = "#3a3a4a"
    _CAND_FG = "#dcdcdc"
    _CAND_HOVER = "#5a5a7a"
    _CAND_ACTIVE = "#6c6c8a"

    def _cand_colors(self) -> dict:
        """Return candidate-popup colours for the current theme."""
        try:
            from Lushan.ui.theme import CTkColors, c
            return {
                "bg": c(CTkColors.PINYIN_CAND_BG),
                "fg": c(CTkColors.PINYIN_CAND_FG),
                "hover": c(CTkColors.PINYIN_CAND_HOVER),
                "active": c(CTkColors.PINYIN_CAND_ACTIVE),
            }
        except Exception:
            pass
        return {"bg": "#3a3a4a", "fg": "#dcdcdc", "hover": "#5a5a7a", "active": "#6c6c8a"}

    def __init__(
        self,
        master: tk.Widget,
        width: int = 30,
        placeholder: str | None = None,
        **entry_kw,
    ):
        bg = entry_kw.pop("bg", entry_kw.pop("background", "#FFFFFF"))
        fg = entry_kw.pop("fg", entry_kw.pop("foreground", "#1a1a1a"))
        font = entry_kw.pop("font", ("Microsoft YaHei", 13))
        super().__init__(master, bg=bg)

        self.placeholder = placeholder
        self._committed: str = ""   # Chinese text already fixed
        self._buffer: str = ""      # current pinyin being composed
        self._candidates: List[str] = []
        self._cand_page: int = 0     # current page (0-indexed)
        self._cand_active: int = -1  # -1 = none highlighted, 0+ = within-page index

        # ---- Entry ----
        self.entry = tk.Entry(self, font=font, bg=bg, fg=fg, width=width, **entry_kw)
        self.entry.pack(fill=tk.X)
        self.entry.bind("<KeyPress>", self._on_key, add=True)
        self.entry.bind("<FocusOut>", self._on_focus_out, add=True)
        self.entry.bind("<Button-1>", self._on_click, add=True)
        if placeholder:
            self.entry.bind("<FocusIn>", self._on_focus_in, add=True)
            self._show_placeholder()

        # ---- candidate popup (floating Toplevel, created on first use) ----
        self._cand_popup: tk.Toplevel | None = None
        self._popup_labels: List[tk.Label] = []
        self._popup_page: tk.Label | None = None

    # ==================================================================
    # Public API
    # ==================================================================
    def get(self) -> str:
        return self._committed + self._buffer

    def set_text(self, text: str):
        self._committed = str(text)
        self._buffer = ""
        self._update_display()
        self._update_candidates()

    def delete(self, first, last=None):
        # Best-effort: clear everything if asked to delete all.
        if first == 0 and (last is None or last == tk.END):
            self._committed = ""
            self._buffer = ""
            self._update_display()
            self._update_candidates()

    def insert(self, index, string):
        self._committed = self._committed[:index] + string + self._committed[index:]
        self._update_display()

    def configure(self, **kw):
        return self.entry.configure(**kw)

    config = configure

    # ==================================================================
    # Display
    # ==================================================================
    def _update_display(self):
        self.entry.delete(0, tk.END)
        display = self._committed + self._buffer
        self.entry.insert(0, display)
        # Place cursor at end of buffer (after committed part).
        self.entry.icursor(len(self._committed) + len(self._buffer))

    # -------- floating candidate popup --------
    def _ensure_popup(self):
        """Create the Toplevel popup once."""
        if self._cand_popup is not None:
            return
        cc = self._cand_colors()
        popup = tk.Toplevel(self)
        popup.overrideredirect(True)
        popup.configure(bg=cc["bg"])
        popup.withdraw()
        inner = tk.Frame(popup, bg=cc["bg"], padx=2, pady=2)
        inner.pack(fill=tk.BOTH, expand=True)
        self._popup_labels = []
        for i in range(self._MAX_CAND_PER_PAGE):
            lbl = tk.Label(
                inner, text="", font=self._CAND_FONT,
                bg=cc["bg"], fg=cc["fg"],
                padx=self._CAND_PADX, pady=self._CAND_PADY, cursor="hand2",
            )
            lbl.pack(side=tk.LEFT)
            lbl.bind("<Button-1>", lambda _e, idx=i: self._pick(idx))
            lbl.bind("<Enter>", lambda _e, idx=i: self._hover(idx, True))
            lbl.bind("<Leave>", lambda _e, idx=i: self._hover(idx, False))
            self._popup_labels.append(lbl)
        self._popup_page = tk.Label(
            inner, text="", font=("Microsoft YaHei", 10),
            bg=cc["bg"], fg="#888888", padx=4,
        )
        self._popup_page.pack(side=tk.LEFT)
        self._cand_popup = popup

    def _position_popup(self):
        """Snap the popup below the Entry on screen."""
        if self._cand_popup is None:
            return
        self.entry.update_idletasks()
        x = self.entry.winfo_rootx()
        y = self.entry.winfo_rooty() + self.entry.winfo_height() + 1
        self._cand_popup.geometry(f"+{x}+{y}")
        self._cand_popup.deiconify()
        self._cand_popup.lift()

    def _hide_popup(self):
        if self._cand_popup is not None:
            self._cand_popup.withdraw()

    # -------- candidate logic --------
    def _update_candidates(self):
        if not self._buffer:
            self._candidates = []
            self._cand_page = 0
            self._cand_active = -1
            self._hide_popup()
            return

        segs = _segment_pinyin(self._buffer)
        partial_prefix = ""

        if segs is None:
            # Try: all but the incomplete tail is valid.
            for cutoff in range(len(self._buffer) - 1, 0, -1):
                segs = _segment_pinyin(self._buffer[:cutoff])
                if segs is not None:
                    partial_prefix = self._buffer[cutoff:]
                    break
            if segs is None:
                # Entire buffer is an incomplete syllable → prefix-match all.
                partial_prefix = self._buffer
                segs = []

        # Build candidates.
        cands: List[str] = []

        if partial_prefix:
            # Prefix match: merge candidates from all matching syllables,
            # preserving primary‑reading‑first order.
            matched = _prefix_syllables(partial_prefix)
            seen: set[str] = set()
            freq_rank = _char_freq_rank()
            raw: List[Tuple[str, int, int]] = []
            idx = _ensure_index()
            for syl in matched:
                for c, _t, tier in idx.get(syl, []):
                    if c not in seen:
                        seen.add(c)
                        raw.append((c, freq_rank.get(c, 99999), tier))
            raw.sort(key=lambda x: x[2] * (500 + x[1] * 2) + x[1])  # hybrid penalty
            cands = [c for c, _, _ in raw]
        elif segs:
            target = segs[0]
            cands = _lookup_candidates(target) if target else []

            if len(segs) >= 2:
                phrase_items = _lookup_phrases("".join(segs))
                seen = set()
                merged: List[str] = []
                for phrase, _freq in phrase_items:
                    if phrase not in seen:
                        merged.append(phrase)
                        seen.add(phrase)
                for c in cands:
                    if c not in seen:
                        merged.append(c)
                        seen.add(c)
                cands = merged

        # Fallback: if no Chinese candidates, offer the raw pinyin itself.
        if not cands and self._buffer:
            cands = [self._buffer]

        self._candidates = cands

        total = len(self._candidates)
        if total == 0:
            self._hide_popup()
            self._cand_active = -1
            self._cand_page = 0
            return

        # Pagination.
        total_pages = max(1, (total + self._MAX_CAND_PER_PAGE - 1) // self._MAX_CAND_PER_PAGE)
        if self._cand_page >= total_pages:
            self._cand_page = total_pages - 1
        if self._cand_active >= self._MAX_CAND_PER_PAGE:
            self._cand_active = -1

        start = self._cand_page * self._MAX_CAND_PER_PAGE
        page_cands = self._candidates[start : start + self._MAX_CAND_PER_PAGE]

        # Ensure popup exists and populate labels.
        self._ensure_popup()
        cc = self._cand_colors()
        for i, lbl in enumerate(self._popup_labels):
            if i < len(page_cands):
                global_idx = start + i + 1
                bg = cc["active"] if i == self._cand_active else cc["bg"]
                lbl.configure(
                    text=f" {global_idx}.{page_cands[i]} ",
                    bg=bg, fg=cc["fg"],
                )
            else:
                lbl.configure(text="", bg=cc["bg"])
        if self._popup_page:
            self._popup_page.configure(
                text=f" ← {self._cand_page + 1}/{total_pages} → "
                if total_pages > 1 else ""
            )
        self._position_popup()

    # ==================================================================
    # Interaction
    # ==================================================================
    def _pick(self, idx: int):
        """Select candidate at *page-local* index."""
        global_idx = self._cand_page * self._MAX_CAND_PER_PAGE + idx
        if global_idx >= len(self._candidates):
            return
        char = self._candidates[global_idx]
        self._commit_candidate(char)

    def _commit_candidate(self, char: str):
        """Insert *char* and advance the pinyin buffer."""
        if not self._buffer:
            return
        segs = _segment_pinyin(self._buffer)
        if segs is None:
            return

        # How many syllables does this candidate consume?
        if len(char) == 1:
            consume = 1  # single char → consume first syllable
        else:
            consume = len(segs)  # phrase → consume all

        # Trim the buffer.
        trimmed = self._buffer
        for _ in range(consume):
            if segs:
                s = segs.pop(0)
                if trimmed.startswith(s):
                    trimmed = trimmed[len(s):]
        self._buffer = trimmed
        self._committed += char
        self._cand_page = 0
        self._cand_active = -1
        self._update_display()
        self._update_candidates()

    def _hover(self, idx: int, entering: bool):
        cc = self._cand_colors()
        global_idx = self._cand_page * self._MAX_CAND_PER_PAGE + idx
        if global_idx < len(self._candidates) and idx < len(self._popup_labels):
            self._popup_labels[idx].configure(
                bg=cc["hover"] if entering else
                (cc["active"] if idx == self._cand_active else cc["bg"])
            )

    def _refresh_cand_labels(self):
        """Redraw candidate labels for current page (no re-segmentation)."""
        total = len(self._candidates)
        if total == 0:
            self._hide_popup()
            return
        total_pages = max(1, (total + self._MAX_CAND_PER_PAGE - 1) // self._MAX_CAND_PER_PAGE)
        start = self._cand_page * self._MAX_CAND_PER_PAGE
        page_cands = self._candidates[start : start + self._MAX_CAND_PER_PAGE]

        cc = self._cand_colors()
        for i, lbl in enumerate(self._popup_labels):
            if i < len(page_cands):
                global_idx = start + i + 1
                bg = cc["active"] if i == self._cand_active else cc["bg"]
                lbl.configure(
                    text=f" {global_idx}.{page_cands[i]} ",
                    bg=bg, fg=cc["fg"],
                )
            else:
                lbl.configure(text="", bg=cc["bg"])
        if self._popup_page:
            self._popup_page.configure(
                text=f" ← {self._cand_page + 1}/{total_pages} → "
                if total_pages > 1 else ""
            )
        self._position_popup()

    # ==================================================================
    # Key handling
    # ==================================================================
    def _on_key(self, event: tk.Event):
        char: str = event.char
        keysym: str = event.keysym

        # ---- Tab / Arrow: cycle active candidate ----
        if keysym in ("Tab", "Down", "ISO_Left_Tab"):
            if self._candidates:
                total = len(self._candidates)
                total_pages = max(1, (total + self._MAX_CAND_PER_PAGE - 1) // self._MAX_CAND_PER_PAGE)
                if keysym == "ISO_Left_Tab" or (
                    keysym == "Tab" and (event.state & 0x0001)
                ):  # Shift+Tab → prev page
                    self._cand_page = (self._cand_page - 1) % total_pages
                else:  # Tab or Down → next page
                    self._cand_page = (self._cand_page + 1) % total_pages
                self._cand_active = -1
                self._refresh_cand_labels()
                return "break"
            return

        if keysym == "Up":
            if self._candidates:
                total_pages = max(1, (len(self._candidates) + self._MAX_CAND_PER_PAGE - 1) // self._MAX_CAND_PER_PAGE)
                self._cand_page = (self._cand_page - 1) % total_pages
                self._cand_active = -1
                self._refresh_cand_labels()
                return "break"
            return

        # ---- Escape: cancel composition ----
        if keysym == "Escape":
            if self._buffer:
                self._buffer = ""
                self._cand_page = 0
                self._cand_active = -1
                self._update_display()
                self._update_candidates()
                return "break"
            return

        # ---- BackSpace ----
        if keysym == "BackSpace":
            if self._buffer:
                self._buffer = self._buffer[:-1]
            elif self._committed:
                self._committed = self._committed[:-1]
            else:
                return
            self._cand_page = 0
            self._cand_active = -1
            self._update_display()
            self._update_candidates()
            return "break"

        # ---- Space: select candidate (only when composing) ----
        if keysym == "space":
            if self._buffer and self._candidates:
                if self._cand_active >= 0:
                    global_idx = self._cand_page * self._MAX_CAND_PER_PAGE + self._cand_active
                else:
                    global_idx = self._cand_page * self._MAX_CAND_PER_PAGE
                if global_idx < len(self._candidates):
                    self._commit_candidate(self._candidates[global_idx])
                    return "break"
            # Not composing (or no candidates): insert literal space.
            self._committed += " "
            self._update_display()
            return "break"

        # ---- Enter: select candidate or commit raw pinyin (only when composing) ----
        if keysym == "Return":
            if self._buffer:
                if self._cand_active >= 0 and self._candidates:
                    global_idx = self._cand_page * self._MAX_CAND_PER_PAGE + self._cand_active
                    if global_idx < len(self._candidates):
                        self._commit_candidate(self._candidates[global_idx])
                        return "break"
                # Commit raw pinyin.
                self._committed += self._buffer
                self._buffer = ""
                self._cand_page = 0
                self._cand_active = -1
                self._update_display()
                self._update_candidates()
                return "break"
            return

        # ---- Digit 1-9: select Nth candidate on current page ----
        if char.isdigit() and 1 <= int(char) <= 9:
            idx = int(char) - 1  # page-local index
            global_idx = self._cand_page * self._MAX_CAND_PER_PAGE + idx
            if global_idx < len(self._candidates):
                self._commit_candidate(self._candidates[global_idx])
                return "break"
            self._committed += char
            self._update_display()
            return "break"

        # ---- Letter a-z: accumulate pinyin ----
        if char.isalpha() and char.isascii():
            self._clear_placeholder()
            self._buffer += char.lower()
            self._cand_page = 0
            self._cand_active = -1
            self._update_display()
            self._update_candidates()
            return "break"

        # ---- Any other key: flush buffer then let through ----
        if self._buffer:
            self._committed += self._buffer
            self._buffer = ""
            self._cand_page = 0
            self._cand_active = -1
            self._update_display()
            self._update_candidates()
        return

    # ==================================================================
    # Placeholder
    # ==================================================================
    def _show_placeholder(self):
        if self.placeholder and not self._committed and not self._buffer:
            self.entry.delete(0, tk.END)
            self.entry.insert(0, self.placeholder)
            self.entry.configure(fg="#AAAAAA")

    def _clear_placeholder(self):
        if self.placeholder and self.entry.get() == self.placeholder:
            self.entry.delete(0, tk.END)
            self.entry.configure(fg="#1a1a1a")

    def _on_focus_in(self, _event):
        self._clear_placeholder()

    def _on_focus_out(self, _event):
        self._show_placeholder()
        # Flush buffer on focus loss.
        if self._buffer:
            self._committed += self._buffer
            self._buffer = ""
            self._update_display()
            self._update_candidates()

    def _on_click(self, _event):
        self._clear_placeholder()


# ======================================================================
# Smoke test
# ======================================================================
if __name__ == "__main__":
    root = tk.Tk()
    root.title("PinyinEntry 测试")
    root.geometry("650x250")
    root.configure(bg="#f0f0f0")

    tk.Label(
        root, text="直接输入拼音 (如 nihao)，候选字会出现在下方：",
        font=("Microsoft YaHei", 12), bg="#f0f0f0",
    ).pack(pady=(20, 6))

    entry = PinyinEntry(
        root, width=40,
        font=("Microsoft YaHei", 15),
        placeholder="在此输入拼音…",
        bg="#ffffff", fg="#1a1a1a",
    )
    entry.pack(pady=(0, 10), padx=20, fill=tk.X)

    tk.Label(
        root, text="Space=首选 1-9=选字 Tab=翻页 Esc=取消 Enter=提交拼音",
        font=("Microsoft YaHei", 9), fg="#888888", bg="#f0f0f0",
    ).pack()

    def show():
        print("→", repr(entry.get()))

    tk.Button(root, text="打印", command=show).pack(pady=8)
    root.mainloop()
