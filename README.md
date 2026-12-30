# File bench

A private, one-person website for converting files and editing PDFs.

- **Convert** JPG, PNG, WebP, AVIF, HEIC, TIFF, BMP, GIF, ICO and PDF, or turn a PDF into Word or text. SVG can be read.
- **Set the result**: your own file name, min and max file size in KB or MB, page size, margins, exact width and height.
- **Several files**: keep them separate, each with its own name, or merge them into one.
- **Log**: every signed-in device, and what each one did.
- **PDF tools**: merge, split, arrange, turn, shrink, resize, number, watermark, add or remove a password.
- **Edit PDFs**: change text in its own font, size and colour; add text and pictures; erase.
- **My files**: the last 10 results, plus favourites that stay until you delete them.

The full list is in [FEATURES.txt](FEATURES.txt).

## Run it on your computer

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python dev.py
```

Open <http://localhost:8010>. The password comes from your private `.env` file (copy `.env.example`). Without one it is the test password in `dev.py`.

## Put it online

See [DEPLOY.md](DEPLOY.md).

## Test

```powershell
.venv\Scripts\python -m pytest
```

## Good to know

- PDFs often hold only the letters they use. If you type one that's missing, the closest matching font draws it and the editor says so.
- Text inside a scanned page is part of a picture. Use Erase, then Add text.
- Uploads are removed after 24 hours and unfinished edits after 48. Results follow the last-10 rule.
- PyMuPDF is licensed under the AGPL. Private use is fine. If you open the site to other people, you must offer them its source code.

To run a temporary version on Vercel, see [VERCEL.md](VERCEL.md).
