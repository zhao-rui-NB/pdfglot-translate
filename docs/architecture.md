# Architecture

PDFGlot edits the original PDF. It removes chosen letters from the drawing instructions
and draws new text on top. Everything else keeps its original instructions.

| Module | Work |
| --- | --- |
| `model.py` | Data shared by the steps |
| `geometry.py` | Boxes on the page and the matrices of the PDF format |
| `reader.py` | Text, position, font and colour of every glyph, and the instruction that draws it |
| `tex.py` | Signs in the fonts of TeX, which often have no names in the PDF |
| `columns.py` | Divides a page into columns by its white space, before lines are read; finds running text, by which tables, drawings and the ends of lines are judged |
| `lines.py` | Puts glyphs together to lines; tells how a line starts and ends |
| `analyze.py` | Paragraphs, headings and lists; finds sentences in table cells; marks code and figure text |
| `contents.py` | Finds the titles, dots and page numbers in a table of contents |
| `stacks.py` | Keeps fractions, roots, sums and bars over names in a sentence together as one piece |
| `formulas.py` | Finds formulas with fractions, which stay as they are |
| `markup.py` | Text of a block as the model gets it, with tags instead of styles |
| `client.py` | Requests to the model server: key, retries, options a model does not accept |
| `progress.py` | File with finished translations, to continue after a stop |
| `translate.py` | Prompts, glossary, and which answer is used |
| `answers.py` | Cleans up answers; checks tags, names and values |
| `languages.py` | Languages with their fonts and wording, and which pairs were tested |
| `layout.py` | Line breaking and font size for Chinese text |
| `font.py` | Embeds the used part of Noto Sans TC or SC with fontTools |
| `writer.py` | Removes glyphs, draws original and Chinese text, moves links, builds bilingual pages |
| `check.py` | Compares the result with the original |
| `report.py` | Report in Chinese |
| `workers.py` | Several processes for long documents: recognising pages and checking the result |
| `document.py` | An open PDF: recognises pages, puts translations on them, saves the result |
| `pipeline.py` | The commands `translate`, `inspect` and `roundtrip` |
| `session.py` | Page by page work with changes by hand and saved work, for the desktop app |
| `cli.py` | Command line |

The desktop app is a package of its own in `desktop/`. Nothing in `src/` knows about it.

| Module in `desktop/pdfglot_desktop` | Work |
| --- | --- |
| `app.py` | The window: connects the core, the pages and the columns |
| `tab.py` | One open document: its state and its core process |
| `columns.py` | Width of the columns; only a line moves while one is pulled |
| `server.py` | The model server: whether it is there, which model is used, the key |
| `guide.py`, `lmstudio.py` | Steps of the first start; finds LM Studio and lets it download a model |
| `core.py` | Second process that works on the PDF; commands and events are tuples |
| `viewer.py` | The pages, original and translation side by side |
| `render.py` | Thread that draws pages with PDFium |
| `find.py` | Finds words in texts and on pages, whatever lines and letter forms they are set in |
| `search.py` | The list of places that a search has found |
| `sidebar.py`, `editor.py` | Columns on the left and on the right |
| `widgets.py`, `look.py` | Own buttons, lists and fields; colours, fonts and icons |
| `screen.py` | What differs between Windows, macOS and Linux: scale, fonts, shortcuts, dark mode |
| `messages.py`, `preferences.py` | Chinese error messages; settings that are remembered |

## Decisions

**Two readers, paired.** pdfplumber gives text and metrics but not the drawing
instruction. `reader.py` walks the content stream with pikepdf and pairs the two in
drawing order. If the count or positions disagree, the page is left unchanged.

**Removing keeps the spacing.** A removed letter becomes an equal movement, so the
letters after it stay in place. Form objects are copied before editing because other
pages may use them.

**Whole runs.** Viewers round the position of each text instruction to pixels. Text is
therefore drawn in the same runs as in the original, not letter by letter.

**Invisible text stays.** Text can be covered, clipped or on a hidden layer. Redrawing it
on top would reveal it. Each page is rendered with and without its text, and letters
that make no difference are not touched. Text that overlaps other text is also drawn
alone, because the other text changes the picture at the same place.

**Comparison.** Pages are rendered at two zoom levels. A difference counts only if it is
visible at both, because rounding can move a letter by one pixel at a certain zoom.

**Looking for faults.** Comparing old and new results shows what a change of the rules did, but not
what was wrong before. `tools/find_faults.py` compares a translated page with its original and lists
text on other text, lines or pictures, text outside of the page, changed fractions, lost subscripts,
numbers and names, words torn apart, and text that is gone. It uses none of the rules in `src/`,
because it would overlook the same things. `tools/try_layout.py` does this for a folder of PDFs with a
stand-in instead of a model and counts the pages with faults. Both can be wrong, so look at the
pictures of the pages. They do not judge the meaning of a translation.

**Tags for styles.** Bold and coloured text is sent as `<b1>…</b1>`, code words and
addresses as `<x1/>`, which the model cannot change. An answer with missing tags, names or
values is requested again; if it still fails, the English stays and the report lists it.

**Failures.** Busy servers and lost connections are tried again with growing waits. A wrong key
stops the run at once, and so do five failed requests in a row. A single failed request keeps the
original text and appears in the report.

**The key** comes from an environment variable or a hidden prompt, never from an option, because
commands are kept in the shell history. It is masked in errors, and redirects are refused because
they could pass it to another server.

**Continuing.** Every accepted translation is written to the progress file at once. Its name in the
file is a hash of the text, model, languages, glossary and prompts, so a change of any of them
leads to a new translation. Stored texts pass the same checks again. Failures are not stored.

**Space.** Chinese text must fit the space of the original paragraph. It may shrink to 85 %;
nothing else on the page moves.

**Tables.** Each cell is judged by its own content, never by column titles. A cell with a
sentence becomes a block of its own whose space is that cell. All other table text keeps its
original instructions. If a cell border runs through text, the cells are not trusted.

**Flow charts.** `docs/flow.zh-TW.md` shows readers how a text is judged. Whoever changes how
text is recognised, chosen or checked also corrects the charts and `docs/rules.zh-TW.md`.
`tests/test_flow.py` fails until somebody has looked at them.

**First start.** The guide only offers steps: LM Studio is started and a model downloaded after a
click, and by LM Studio itself. A cloud service is never chosen by the app. When the address changes
to another server, the key and the model are forgotten, so that no key reaches the wrong one.

**Desktop app.** Every open document has a second process for its PDF work, so the window
never waits. If that process stops, the window starts a new one and opens the saved work
again. Work is found by the content of the PDF, and each block by its text and place, so old
work never lands on another block. Saved work is cleared only after a question, by the core, and
never that of an open document.

**Smooth pages.** Tk takes a picture only in one piece, which stops the window for a tenth of a
second if it is large. Pages are therefore shown in tiles, and no drawing spends more than about
ten milliseconds on new ones. Until a page is sharp, or translated, the last picture of it is
shown. While nothing else happens, translated pages near the current one are prepared. The
window keeps a limited number of them and forgets those that are far away.

**Export.** A page without a translation is copied as it is. Other pages are recognised again,
in several processes if there are many. A recognised page refers to objects of the PDF, which
travel between processes as their number in the file.

**Monitors.** All sizes, also those of fonts, are pixels computed for the scale of the monitor
and the size a person chose for the interface. When the window lands on a monitor with another
scale, everything in it is built again from the state of the app. Nothing is stretched, so
nothing drifts.

**Packages.** The workflow `package` makes an installer and a portable version for Windows, a disk
image for each kind of Mac and an AppImage for Linux. Each one is started as people get it,
translates 28 pages and exports them. A missing licence of a packed part stops the build.

**Licences.** PyMuPDF is not used because of its AGPL licence. No code is copied from
other translation tools.
