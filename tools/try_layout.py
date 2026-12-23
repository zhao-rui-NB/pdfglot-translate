"""Translate PDFs without a model, and look for faults on the pages.

A stand-in writes Chinese letters, about as many as a translation needs, and keeps names and
numbers. It is always the same and takes no time, so many pages can be checked after a change
of the rules. It says nothing about the quality of real translations.

    python tools/try_layout.py folder-with-pdfs results --most 40
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path

import pypdfium2 as pdfium
from find_faults import compare_pages, parse_pages, save_pictures

from pdfglot.answers import TAG, find_problem, fixed_parts
from pdfglot.document import Document
from pdfglot.font import Fonts
from pdfglot.languages import LANGUAGES
from pdfglot.model import PdfglotError
from pdfglot.translate import split_spans

LETTERS = "這是用來測試版面的文字內容"
SHARE = 0.45  # Chinese letters for each English one


def stand_in(source: str) -> str:
    """The text with every ordinary word replaced. Tags, names and numbers stay."""
    fixed = {part for part in fixed_parts(source)}
    out, count = [], 0
    for piece in re.split(rf"({TAG.pattern}|\s+)", source):
        if not piece or TAG.fullmatch(piece):
            out.append(piece or "")
            continue
        if piece.isspace():
            continue
        name = re.search(r"\d|_|\w[A-Z]", piece) or not re.search("[a-z]{2}", piece)
        if name or any(part in piece for part in fixed):
            out.append(f" {piece} ")
            continue
        length = max(1, round(SHARE * sum(c.isalpha() for c in piece)))
        out.append("".join(LETTERS[(count + i) % len(LETTERS)] for i in range(length)))
        out.append({".": "。", ",": "，", ":": "：", ";": "；"}.get(piece[-1], ""))
        count += length
    return re.sub(" +", " ", "".join(out)).strip()


def translate(source: Path, target: Path, numbers: list[int]) -> None:
    with Document(source) as document:
        results = [document.recognise(number, LANGUAGES["en"]) for number in numbers]
        for block in (b for result in results for b in result.blocks if not b.keep):
            answer = stand_in(block.source)
            block.problem = find_problem(block.source, answer)  # then the original stays
            block.translation = split_spans(answer, block)
        document.write(results, target, Fonts(LANGUAGES["zh-TW"].fonts), bilingual=False)


def choose(count: int, most: int | None) -> list[int]:
    """Pages from the whole file, in groups of four, because headers need their neighbours."""
    if not most or count <= most:
        return list(range(1, count + 1))
    groups = max(1, most // 4)
    starts = {round(i * (count - 4) / max(1, groups - 1)) for i in range(groups)}
    return sorted({start + i + 1 for start in starts for i in range(4)})


def work(source: Path, folder: Path, name: str, numbers: list[int], pictures: bool) -> list[dict]:
    target = folder / f"{name}_{numbers[0]:04}.pdf"
    target.unlink(missing_ok=True)
    translate(source, target, numbers)
    faults = compare_pages(source, target, list(enumerate(numbers)))
    if pictures:
        save_pictures(faults, source, target, numbers, folder / "pictures")
    return [{"file": name, **asdict(fault)} for fault in faults]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path, help="a PDF, or a folder that is searched for PDFs")
    parser.add_argument("results", type=Path, help="folder for reports, PDFs and pictures")
    parser.add_argument("--most", type=int, help="pages of each PDF, spread over the whole file")
    parser.add_argument("--pages", type=parse_pages, help="as 8-10,21")
    parser.add_argument("--pictures", action="store_true", help="save the pages with faults")
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args()
    files = sorted(args.source.rglob("*.[pP][dD][fF]")) if args.source.is_dir() else [args.source]
    args.results.mkdir(parents=True, exist_ok=True)
    start, faults, checked = time.monotonic(), [], {}
    with ProcessPoolExecutor(args.workers, multiprocessing.get_context("spawn")) as pool:
        jobs = {}
        for file in files:
            with pdfium.PdfDocument(file) as pdf:
                numbers = args.pages or choose(len(pdf), args.most)
            checked[file.stem] = len(numbers)
            for i in range(0, len(numbers), 8):
                part = numbers[i : i + 8]
                job = pool.submit(work, file, args.results, file.stem, part, args.pictures)
                jobs[job] = file.stem, part
        failed = []
        for job in as_completed(jobs):
            try:
                faults += job.result()
            except (PdfglotError, pdfium.PdfiumError, ValueError) as error:
                failed.append(jobs[job])
                print(f"{jobs[job]}: {error}", file=sys.stderr)
    faults.sort(key=lambda f: (f["file"], f["page"]))
    for name, numbers in failed:
        checked[name] -= len(numbers)
    (args.results / "faults.json").write_text(
        json.dumps({"pages": checked, "faults": faults}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    pages = sum(checked.values())
    bad = {(f["file"], f["page"]) for f in faults}
    print(f"{pages} pages, {len(bad)} with faults, {time.monotonic() - start:.0f} s")
    for kind in sorted({f["kind"] for f in faults}):
        found = [f for f in faults if f["kind"] == kind]
        print(f"{kind}\t{len(found)}\t{len({(f['file'], f['page']) for f in found})} pages")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
