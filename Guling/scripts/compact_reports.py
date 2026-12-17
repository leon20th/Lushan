"""显式迁移旧报告。压缩逐字节核对，索引提交后才移除等价原件。"""
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile


def pack(path):
    raw = path.read_bytes()
    doc = json.loads(raw)
    md = path.with_suffix(".md")
    if md.exists() and md.read_bytes() != doc["markdown"].encode():
        raise ValueError(f"独立 Markdown 与存档内容不同，保留原件 {md}")
    target = path.with_suffix(".json.gz")
    if not target.exists():
        with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            temp.write(gzip.compress(raw, compresslevel=5))
        Path(temp.name).replace(target)
    if gzip.decompress(target.read_bytes()) != raw:
        raise ValueError(f"压缩验证失败 {target}")
    return path


def compact(root):
    root = Path(root)
    paths = [p for p in root.glob("*/*.json") if len(p.parent.name) == 24 and
             all(c in "0123456789abcdef" for c in p.parent.name)]
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(pack, paths))
    index = root / "archive.sqlite3"
    if index.exists():
        db = sqlite3.connect(index)
        try:
            with db:
                for ident, old in db.execute("SELECT id,json_path FROM reports WHERE json_path LIKE '%.json'").fetchall():
                    target = root.joinpath(*Path(old).parts[-2:]).with_suffix(".json.gz")
                    if not target.exists():
                        raise FileNotFoundError(old)
                    db.execute("UPDATE reports SET json_path=? WHERE id=?", (str(target.absolute()), ident))
        finally:
            db.close()
    for src in paths:
        src.with_suffix(".md").unlink(missing_ok=True)
        src.unlink()
    return len(paths)


if __name__ == "__main__":
    print("已验证并压缩", compact(Path(__file__).absolute().parents[1] / ".user_data/theme_reports"))
