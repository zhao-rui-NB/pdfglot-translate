"""Command line interface."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .languages import LANGUAGES, TESTED
from .model import PdfglotError
from .pipeline import PageResult, inspect, roundtrip, translate
from .report import make_report
from .translate import Settings, load_glossary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdfglot", description="Translate PDFs with a local LLM, keeping the layout."
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, run, suffix: str, text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=text, description=text)
        command.add_argument("input", type=Path)
        command.add_argument("-o", "--output", type=Path, help=f"default: <input>{suffix}")
        command.add_argument("--pages", help="for example 8-10,21 (default: all pages)")
        command.set_defaults(run=run, suffix=suffix)
        return command

    def add_source(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--source",
            choices=LANGUAGES,
            default="en",
            help="language of the PDF: %(choices)s (default: %(default)s)",
        )

    command = add("translate", run_translate, ".<target>.pdf", "translate a PDF")
    add_source(command)
    command.add_argument(
        "--target",
        choices=LANGUAGES,
        default="zh-TW",
        help="language to translate into (default: %(default)s)",
    )
    command.add_argument("--model", help="default: the only text model the server offers")
    command.add_argument("--url", default=Settings.url, help="default: %(default)s")
    command.add_argument(
        "--mode",
        choices=["bilingual", "translated"],
        default="bilingual",
        help="original left and translation right, or only the translation (default: %(default)s)",
    )
    command.add_argument("--glossary", type=Path, help="CSV file: term, translation")
    command.add_argument(
        "--workers",
        type=int,
        metavar="N",
        default=Settings.workers,
        help="parallel requests (%(default)s)",
    )
    command = add(
        "inspect", run_inspect, ".inspect.pdf", "mark what would be translated, without a model"
    )
    add_source(command)
    add("roundtrip", run_roundtrip, ".roundtrip.pdf", "write the same text back, to test a PDF")
    return parser


def show(text: str) -> None:
    if sys.stderr.isatty():
        print(f"\r{text:<40}", end="", file=sys.stderr, flush=True)


def warn_about_text(results: list[PageResult], source: str) -> None:
    blocks = [b for r in results for b in r.blocks]
    if not any(b.lines for b in blocks) and not any(r.skipped for r in results):
        print("no text found, these may be scanned pages (there is no OCR)", file=sys.stderr)
    other = sum(b.keep == "不是原文的語言" for b in blocks)
    if other > sum(not b.keep for b in blocks):
        print(f"most of the text is not in the language {source!r}, see --source", file=sys.stderr)


def run_translate(args: argparse.Namespace, output: Path) -> int:
    if args.source == args.target:
        raise PdfglotError("--source and --target are the same language")
    pair = f"{args.source} → {args.target}"
    if (args.source, args.target) not in TESTED:
        pair += "（這個組合還沒有用實際文件測試過）"
        print(f"{args.source} to {args.target} has not been tested yet", file=sys.stderr)
    settings = Settings(
        url=args.url,
        model=args.model,
        workers=args.workers,
        glossary=load_glossary(args.glossary) if args.glossary else {},
        source=LANGUAGES[args.source],
        target=LANGUAGES[args.target],
    )
    report = output.with_suffix(".report.md")
    if report.exists():
        raise PdfglotError(f"the report already exists, choose another name: {report}")
    results = translate(
        args.input, output, args.pages, settings, args.mode == "bilingual", progress=show
    )
    model = args.model or "LM Studio 目前載入的模型"
    report.write_text(make_report(results, args.input.name, model, pair), encoding="utf-8")
    show("")
    placed = sum(len(r.placed) for r in results)
    failed = sum(bool(b.problem) for r in results for b in r.blocks)
    print(f"{placed} blocks translated, {failed} left as they were")
    warn_about_text(results, args.source)
    print(output)
    print(report)
    return 1 if failed or any(r.skipped or r.damaged for r in results) else 0


def run_inspect(args: argparse.Namespace, output: Path) -> int:
    results = inspect(args.input, output, args.pages, show, LANGUAGES[args.source])
    show("")
    for result in results:
        if result.skipped:
            print(f"page {result.number}: would stay unchanged, {result.skipped}")
        else:
            kept = sum(bool(b.keep) for b in result.blocks)
            print(f"page {result.number}: translate {len(result.blocks) - kept}, keep {kept}")
    warn_about_text(results, args.source)
    print(output)
    return 0


def run_roundtrip(args: argparse.Namespace, output: Path) -> int:
    checks = roundtrip(args.input, output, args.pages)
    for check in checks:
        if check.skipped:
            print(f"page {check.number}: left unchanged, {check.skipped}")
        elif not check.looks_same:
            text = "same" if check.text_matches else "DIFFERENT"
            print(
                f"page {check.number}: {check.changed_pixels} pixels differ "
                f"(largest difference {check.max_difference}/255), text {text}"
            )
    passed = sum(check.looks_same for check in checks)
    identical = sum(check.identical for check in checks)
    print(f"{passed} of {len(checks)} pages look the same, {identical} of them pixel for pixel")
    print(output)
    return 0 if passed == len(checks) else 1


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # a console may lack letters of a file name
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    try:
        suffix = args.suffix.replace("<target>", getattr(args, "target", ""))
        return args.run(args, args.output or args.input.with_suffix(suffix))
    except PdfglotError as error:
        print(f"pdfglot: {error}", file=sys.stderr)
        return 2
    except OSError as error:  # for example no permission to write the output
        print(f"pdfglot: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\npdfglot: stopped, nothing was saved", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
