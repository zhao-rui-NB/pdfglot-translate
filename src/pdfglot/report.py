"""A short report about what was translated and what was not."""

from __future__ import annotations

from collections import Counter

from .pipeline import PageResult


def make_report(
    results: list[PageResult], source: str, model: str, languages: str = "en → zh-TW"
) -> str:
    done = sum(len(r.placed) for r in results)
    failed = [(r, b) for r in results for b in r.blocks if b.problem]
    out = [
        "# 翻譯報告",
        "",
        f"- 原檔：{source}",
        f"- 模型：{model}",
        f"- 語言：{languages}",
        f"- 頁數：{len(results)}",
        f"- 已翻譯：{done} 段",
        f"- 該翻譯但保留原文：{len(failed)} 段",
    ]
    damaged = [str(r.number) for r in results if r.damaged]
    out.append(f"- 翻譯範圍以外有變動的頁：{'、'.join(damaged) or '無'}")
    for result in results:
        if result.skipped:
            out.append(f"- 第 {result.number} 頁整頁保持原樣：{result.skipped}")
    if failed:
        out += ["", "## 需要人工查看", "", "| 頁 | 原因 | 原文 |", "| --- | --- | --- |"]
        for result, block in failed:
            text = block.source.replace("|", "\\|")
            reason = block.problem.replace("|", "\\|")
            out.append(f"| {result.number} | {reason} | {text} |")
    lost = sum(r.lost_links for r in results)
    if lost:
        out += ["", f"有 {lost} 個連結指向沒有輸出的頁面，已移除。"]
    small = [(r.number, p.scale) for r in results for _, p in r.placed if p.scale < 1]
    if small:
        out += ["", "## 為了放進原位而縮小的文字", ""]
        for (number, scale), count in sorted(Counter(small).items()):
            out.append(f"- 第 {number} 頁：{count} 段縮成 {scale:.0%}")
    kept = Counter(b.keep for r in results for b in r.blocks if b.keep)
    if kept:
        out += ["", "## 依規則保持原樣", ""]
        out += [f"- {reason}：{count} 處" for reason, count in kept.most_common()]
    return "\n".join(out) + "\n"
