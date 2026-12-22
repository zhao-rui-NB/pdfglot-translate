# PDFGlot

[繁體中文](README.md)

PDFGlot translates English PDF datasheets and technical documents into Traditional Chinese
with a model on your own computer, and keeps the original layout.

![The English page on the left and the translated page on the right](docs/images/demo.png)

> **Early version.** Always check important values against the original.

Python 3.11 or newer and a server with an OpenAI-compatible API are required. The default is
[LM Studio](https://lmstudio.ai) on port 1234. It was tested with the model `hy-mt3-1.8b`.

```
git clone https://github.com/zhao-rui-NB/pdfglot-translate.git
cd pdfglot-translate
pip install .
pdfglot translate examples/demo.pdf
```

`pdfglot translate --help` lists all options. Only translation into Traditional Chinese has been
tested. There is no OCR, and a stopped translation cannot be resumed. Reports are in Chinese.

The [Chinese README](README.md) has the full instructions, and
[docs/architecture.md](docs/architecture.md) explains how the program works.

Code: [MIT](LICENSE). Bundled Noto Sans fonts: [SIL Open Font License](src/pdfglot/fonts/OFL.txt).
