<h1>
  <img src="docs/images/readme-en.svg" alt="PDFGlot" width="640">
</h1>

**[Download the app](https://github.com/zhao-rui-NB/pdfglot-translate/releases/latest)** (Windows, macOS, Linux) | [繁體中文](README.md)

PDFGlot translates English PDF datasheets and technical documents into Traditional Chinese
with a model on your own computer, and keeps the original layout.

![The English page on the left and the translated page on the right](docs/images/demo.png)

These are real results of the local model `hy-mt3-1.8b`, not corrected by hand. The pages are
[generated](examples/make_samples.py) and their content is invented.

![A register table: only the descriptions are translated](docs/images/sample-registers.png)

![Running text: code on grey, bold names and links keep their place](docs/images/sample-text.png)

<details>
<summary>More: a paper with two columns, blocks of code</summary>

![A paper with two columns](docs/images/sample-paper.png)

![Blocks of code](docs/images/sample-code.png)

</details>

> **Before you use it:** always check important values, tables and formulas against the original.
> A translation can have a wrong unit or lose a "not", and complex pages can lose their layout.
> On 74 pages from 28 PDFs that were not used directly in development, about one page in seven had
> a serious fault, such as mixed columns or a formula covered by the translation. Three more pages
> were not translated at all and are not counted.

Python 3.11 or newer and a server with an OpenAI-compatible API are required. The default is
[LM Studio](https://lmstudio.ai) on port 1234. It was tested with the model `hy-mt3-1.8b`.

```
git clone https://github.com/zhao-rui-NB/pdfglot-translate.git
cd pdfglot-translate
pip install .
pdfglot translate examples/demo.pdf
```

For another server, use `--url` and `--model`. If it wants an API key, the tool asks for it, or reads
it from the environment variable `PDFGLOT_API_KEY`. A cloud service receives the text of the document
and may charge for it. Keys and retries were tested only with a simulated server.

If a translation is stopped, run the same command again to continue. Until it is finished, the
translated text is kept in a `.pdfglot-progress.jsonl` file next to the output.

`pdfglot translate --help` lists all options. Only translation into Traditional Chinese has been
tested. There is no OCR. Reports are in Chinese.

There is also a desktop app (in Chinese) for Windows, macOS and Linux on the
[Releases](https://github.com/zhao-rui-NB/pdfglot-translate/releases/latest) page.
On macOS and Linux only automatic tests have been run so far.

The [Chinese README](README.md) has the full instructions, and
[docs/architecture.md](docs/architecture.md) explains how the program works.

Code: [MIT](LICENSE). Bundled Noto Sans fonts: [SIL Open Font License](src/pdfglot/fonts/OFL.txt).
