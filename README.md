# What is this?

Given a Goodreads library export CSV, this tool downloads book covers from the Open Library API and creates an annual collage of the books you read. This was created out of personal desire to print and frame posters representing a year in reading. See [Examples](#examples) below.

# How do I use it?

No Python installation is required: download a pre-built archive for your operating system from the [latest release](https://github.com/dmmatson/gr-collage/releases/latest) and extract it.

1. Export your Goodreads library as a CSV:
   - In Goodreads, open **My Books**.
   - Under **Import and export**, click **Export library**.
2. Run the downloaded executable from a terminal, passing the CSV path and the year you want. For example:

```bash
./grcollage goodreads_library_export.csv -y 2025
```

On Windows, use `grcollage.exe` instead. On macOS, you may need to right-click the executable and choose **Open** the first time.

The tool reads only books on the **Read** shelf and selects those whose **Date Read** (or **Date Added**) falls in the requested calendar year.

The default output is `read-<year>.jpg` (for example, `read-2025.jpg`).

You can customize the output with these optional parameters:

```
-y, --year YEAR
  Calendar year of read books to include. Default: the current year

-d {date_read,date_added}, --date {date_read,date_added}
  Which date to use for the year filter. Default: date_read

--min-width MIN_WIDTH
  Minimum width of collage. Default: 6

--min-height MIN_HEIGHT
  Minimum height of collage. Default: 6

-s, --swap-width-height
  Prefer height over width in the rectangular layout algorithm. Useful for a wide image.

-o OUTPUT, --output OUTPUT
  Output image path. Default: read-<year>.jpg

--delay DELAY
  Minimum seconds between Open Library requests. Default: 1.0

--retries RETRIES
  Retries for failed or rate-limited Open Library requests. Default: 3

--timeout TIMEOUT
  HTTP timeout in seconds. Default: 30.0

--cache-dir CACHE_DIR
  Directory for cached cover images. Default: .cache/gr-collage
```

# Notes

- The tool is deliberately gentle with [Open Library's free API](https://openlibrary.org/developers/api). If it seems slow when you read a lot of books, it's because we're trying not to overload them with requests for cover images.
- The script might remove image(s) from the collage in order to make a rectangle.
- Books without an identifiable cover are skipped. A summary line reports how many were missing.

# Development

Developers can run the tool from source with Python 3.12+ (the released executables are built with Python 3.14):

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install .
grcollage goodreads_library_export.csv -y 2025
```

`pip` is just an example; any PEP-compliant tool (such as `uv`, `pdm`, or `poetry`) can install `pyproject.toml`.

Standalone executables for Linux, macOS, and Windows are built by GitHub Actions; see [.github/workflows/build-executables.yml](.github/workflows/build-executables.yml).

# Examples

### Raw Output

![images/collage](images/collage.jpg)

### Inspiration (with additional manual editing)

![frame](images/frame.png)

# Based On

https://joshualoong.com/2019/02/05/Programmatically-Creating-a-500-Book-Cover-Collage/

# Disclaimer

This project is not affiliated with Goodreads, Amazon, or the Internet Archive.

I have no idea if this is against Goodreads' or Open Library's terms of service. Use at your own risk.
