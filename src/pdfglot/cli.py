"""Command line interface."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from . import __version__
from .client import KEY_VARIABLE, check_key, is_exposed
from .document import PageResult
from .languages import LANGUAGES, TESTED
from .model import Keep, PdfglotError
from .pipeline import inspect, roundtrip, translate
from .progress import progress_path
from .report import make_report
from .translate import Settings, load_glossary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdfglot", description="Translate PDFs with a local LLM, keeping the layout."
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text, suffix, run, options in COMMANDS:
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(run=run, suffix=suffix)
        add_file_options(command, suffix)
        for add_options in options:
            add_options(command)
    return parser


def add_file_options(command: argparse.ArgumentParser, suffix: str) -> None:
    command.add_argument("input", type=Path)
    command.add_argument("-o", "--output", type=Path, help=f"default: <input>{suffix}")
    command.add_argument("--pages", help="for example 8-10,21 (default: all pages)")


def add_source_option(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--source",
        choices=LANGUAGES,
        default="en",
        help="language of the PDF: %(choices)s (default: %(default)s)",
    )


def add_translation_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--target",
        choices=LANGUAGES,
        default="zh-TW",
        help="language to translate into (default: %(default)s)",
    )
    command.add_argument("--model", help="default: the only text model the server offers")
    command.add_argument(
        "--url",
        default=Settings.url,
        help=f"default: %(default)s; a key is read from the environment variable {KEY_VARIABLE}",
    )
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
        help="parallel requests (default: the setting of the loaded model in LM Studio, else 4)",
    )


def show(text: str) -> None:
    if sys.stderr.isatty():
        print(f"\r{text:<40}", end="", file=sys.stderr, flush=True)


def warn_about_text(results: list[PageResult], source: str) -> None:
    blocks = [b for r in results for b in r.blocks]
    if not any(b.lines for b in blocks) and not any(r.skipped for r in results):
        print("no text found, these may be scanned pages (there is no OCR)", file=sys.stderr)
    other = sum(b.keep == Keep.LANGUAGE for b in blocks)
    if other > sum(not b.keep for b in blocks):
        print(f"most of the text is not in the language {source!r}, see --source", file=sys.stderr)


def ask_key() -> str:
    show("")
    return getpass.getpass("\nThe server needs an API key (not shown, not saved): ")


def show_progress_file(output: Path) -> None:
    path = progress_path(output)
    if path.exists() and not output.exists():
        print(f"Finished translations are kept in {path}", file=sys.stderr)
        print("Run the same command again to continue.", file=sys.stderr)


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
        key=check_key(os.environ.get(KEY_VARIABLE)),
        ask_key=ask_key if sys.stdin and sys.stdin.isatty() else None,
        workers=args.workers,
        glossary=load_glossary(args.glossary) if args.glossary else {},
        source=LANGUAGES[args.source],
        target=LANGUAGES[args.target],
    )
    if settings.key and is_exposed(args.url):
        print("warning: the key and the text are sent without encryption (http)", file=sys.stderr)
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
    if progress_path(output).exists():
        print(
            "The server did not answer some requests. To try only these again, "
            "delete or move the two files and run the same command.",
            file=sys.stderr,
        )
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


# Name, description, ending of the output file, function to run, groups of further options
COMMANDS = [
    (
        "translate",
        "translate a PDF",
        ".<target>.pdf",
        run_translate,
        [add_source_option, add_translation_options],
    ),
    (
        "inspect",
        "mark what would be translated, without a model",
        ".inspect.pdf",
        run_inspect,
        [add_source_option],
    ),
    (
        "roundtrip",
        "write the same text back, to test a PDF",
        ".roundtrip.pdf",
        run_roundtrip,
        [],
    ),
]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # a console may lack letters of a file name
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    suffix = args.suffix.replace("<target>", getattr(args, "target", ""))
    output = args.output or args.input.with_suffix(suffix)
    try:
        return args.run(args, output)
    except (PdfglotError, OSError) as error:  # OSError: for example no permission to write
        if sys.stderr.isatty():  # leave the line with the progress
            print(file=sys.stderr)
        print(f"pdfglot: {error}", file=sys.stderr)
        code = 2
    except KeyboardInterrupt:
        print("\npdfglot: stopped", file=sys.stderr)
        code = 130
    show_progress_file(output)
    return code


if __name__ == "__main__":
    sys.exit(main())
