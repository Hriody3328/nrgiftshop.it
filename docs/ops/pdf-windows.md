# PDF libraries on a Windows PC (WeasyPrint)

The report PDFs (plan-025) are made by WeasyPrint, which needs the native Pango libraries. Each
Windows PC installs them once. Without them the app and the tests still run (the tests use a fake
and skip the real render); only the PDF downloads fail. The Docker image and CI install their own
libraries.

## Install

1. Install MSYS2, keeping the default folder `C:\msys64`:
   ```
   winget install MSYS2.MSYS2
   ```
2. Open the **MSYS2 UCRT64** shell (Start menu) and run:
   ```
   pacman -S --needed --disable-download-timeout mingw-w64-ucrt-x86_64-pango
   ```
3. In the project folder: `uv sync`.
4. Restart the dev server.

With the default folder nothing else is needed: WeasyPrint 70 looks in `C:\msys64\ucrt64\bin` by
itself. If MSYS2 is somewhere else, point to it and restart VS Code and the terminals (a line in
`.env` works too for the app, not for `python -c`):

```
setx WEASYPRINT_DLL_DIRECTORIES "C:\msys64\ucrt64\bin"
```

## Check

```
.venv/Scripts/python -c "import weasyprint; print(weasyprint.__version__)"
.venv/Scripts/python -m pytest tests/integrations/test_pdf.py -rs
```

The second command must show no skipped test.

## Troubleshooting

- **`cannot load library 'gobject-2.0-0'`** (or `pango-1.0-0`): the DLLs are not found. Check that
  `C:\msys64\ucrt64\bin\libpango-1.0-0.dll` exists (step 2; the package must be the `ucrt-x86_64`
  one). If `WEASYPRINT_DLL_DIRECTORIES` is set, it replaces the default folders: it must name the
  right one, or remove it.
- **`pacman` stops with a download timeout:** run the command of step 2 again.
- **`Fontconfig error: Cannot load default config file`:** a warning only; the reports ship their
  own fonts.
- **A name shows as empty boxes in a PDF:** the report fonts have Latin letters only; other scripts
  come from the fonts installed on the computer.
