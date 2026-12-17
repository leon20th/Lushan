"""Daily exact substring postings. Missing or changed inputs use the original reader."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from functools import lru_cache
import gzip
import sqlite3
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1].parent / "TradingMan"))

from Lushan.data.theme_report import DATASET, CN_TZ, _news_day, clean_text
from AshareData.datautils.event_model import classify

FOLDERS = ("news_cls", "news_em724")


def location(dataset):
    return Path(dataset) / "built_data/event_text/news_index.sqlite"


def stamp(path):
    stat = path.stat()
    return f"{stat.st_mtime_ns}:{stat.st_size}"


@lru_cache(None)
def version():
    from Lushan.data import fundamental_risks, material_events, theme_report
    return "|".join(stamp(Path(p)) for p in
                    (__file__, fundamental_risks.__file__, material_events.__file__, theme_report.__file__))


def files(dataset, today):
    for folder in FOLDERS:
        for i in range(30):
            path = Path(dataset) / "scrap_data" / folder / f"{today-timedelta(days=i)}.json"
            if path.is_file():
                yield path


def lookup(dataset, today, words, risk=False):
    words = tuple(dict.fromkeys(w for w in words if w))
    path = location(dataset)
    if not words or not path.exists():
        return None
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=.2)) as db:
            db.execute("BEGIN")
            if not all(db.execute("SELECT 1 FROM words WHERE word=?", (w,)).fetchone() for w in words):
                return None
            stamps = dict(db.execute("SELECT file,stamp FROM sources"))
            current = list(files(dataset, today))
            result = {p: [] for p in current}
            by_key = {p.parent.name + "/" + p.name: p for p in current}
            if any(stamps.get(k) != stamp(p) + version() for k, p in by_key.items()):
                return None
            hits = {}
            for word in words:
                for key, seq, title, body, ident in db.execute(
                    "SELECT file,seq,title,body,ident FROM hits WHERE word=? AND risk=?", (word, int(risk))
                ):
                    if key in by_key:
                        hits[key, seq] = (title, body, ident)
            for (key, seq), row in sorted(hits.items()):
                result[by_key[key]].append(row)
            return result
    except (sqlite3.Error, OSError):
        return None


def build(dataset, today, words, predict=classify):
    from Lushan.data.fundamental_risks import _risk_file
    path = location(dataset)
    path.parent.mkdir(parents=True, exist_ok=True)
    prefixes = defaultdict(list)
    for word in words:
        prefixes[word[:2]].append(word)
    def matches(text):
        for prefix in {text[i:i+2] for i in range(len(text)-1)}:
            for word in prefixes.get(prefix, ()):
                if word in text:
                    yield word
    count = 0
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS sources(file TEXT PRIMARY KEY,stamp TEXT);
            CREATE TABLE IF NOT EXISTS words(word TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS hits(word TEXT,risk INT,file TEXT,seq INT,title TEXT,body TEXT,ident TEXT);
            CREATE INDEX IF NOT EXISTS by_word ON hits(word,risk);
            CREATE INDEX IF NOT EXISTS by_file ON hits(file);
        """)
        if set(words) != {r[0] for r in db.execute("SELECT word FROM words")}:
            with db:
                db.execute("DELETE FROM sources")
                db.execute("DELETE FROM hits")
                db.execute("DELETE FROM words")
                db.executemany("INSERT INTO words VALUES (?)", ((w,) for w in words))
        for p in files(dataset, today):
            key = p.parent.name + "/" + p.name
            token = stamp(p) + version()
            if db.execute("SELECT 1 FROM sources WHERE file=? AND stamp=?", (key, token)).fetchone():
                continue
            stat = p.stat()
            args = stat.st_mtime_ns, stat.st_size
            rows, starts, corpus = _news_day(p, *args, 10000)
            hits, texts = [], []
            for i, row in enumerate(rows):
                end = starts[i+1]-1 if i+1 < len(rows) else len(corpus)
                found = list(matches(corpus[starts[i]:end]))
                hits.extend((w, 0, key, i, *row) for w in found)
                if found:
                    texts.append(dict(title=row[0], text=row[1]))
            for i, (ident, title, text) in enumerate(_risk_file(str(p), *args)):
                hits.extend((w, 1, key, i, title, text, ident) for w in matches(text))
            if texts:
                predict(texts, semantic=True)
            if stamp(p) + version() != token:
                raise RuntimeError(f"新闻文件正在更新 {p}")
            with db:
                db.execute("DELETE FROM hits WHERE file=?", (key,))
                db.executemany("INSERT INTO hits VALUES (?,?,?,?,?,?,?)", hits)
                db.execute("INSERT OR REPLACE INTO sources VALUES (?,?)", (key, token))
            count += 1
            print(key, len(texts), flush=True)
    return count


def warm_announcements(dataset, today):
    path = Path(dataset) / "scrap_data/sina_ann/history_20200101/ann.sqlite"
    if not path.exists():
        return
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        rows = db.execute("""SELECT title,body FROM base CROSS JOIN docs USING(id)
            WHERE day BETWEEN ? AND ? AND error='' AND chars>=100""",
            ((today-timedelta(days=7)).isoformat(), today.isoformat()))
        while batch := rows.fetchmany(256):
            texts = [dict(title=clean_text(title, 500), text=gzip.decompress(body).decode()[:3500])
                     for title, body in batch]
            classify(texts, semantic=True)


if __name__ == "__main__":
    from AshareData.utils.exchanges_utils.stock_utils import get_all_codes, stock_code_to_name
    codes = set(get_all_codes(bare=True))
    words = codes | {n for c in codes if (n := stock_code_to_name(c)) and len(n) >= 2}
    today = datetime.now(CN_TZ).date()
    print("更新新闻文件", build(DATASET, today, words), flush=True)
    warm_announcements(DATASET, today)
