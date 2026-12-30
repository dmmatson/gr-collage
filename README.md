# What is this?

Given a Goodreads library export CSV, this script will download the book covers from the Open Library API and create an annual collage of the books you read.

This was created out of personal desire to print and frame posters representing a year in reading. See [Examples](#examples) below.

# How do I use it?

### Requirements

- Python 3.12+

### Steps

Export your Goodreads library as a CSV:

1. In Goodreads, open **My Books**.
2. Under **Import and export**, click **Export library**.
3. Save the downloaded file as `goodreads_library_export.csv` in this directory (or pass another path to the script).

Install the project into a virtual environment and run the `grcollage` command (the examples below use `pip`; you can use your preferred PEP-compliant tool instead):

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install .
grcollage goodreads_library_export.csv -y 2025
```

The script reads only books on the **Read** shelf and selects those whose **Date Read** (or **Date Added**) falls in the requested calendar year. Covers are looked up by ISBN first, then by Open Library search as a fallback.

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

- The script is deliberately gentle with [Open Library's free API](https://openlibrary.org/developers/api). If it seems slow when you read a lot of books, it's because we're trying not to overload them with requests for cover images.
- The script might remove image(s) from the collage in order to make a rectangle.
- Books without an identifiable cover are skipped. A summary line reports how many were missing.

# Examples

### Raw Output

![images/collage](https://github.com/dmmatson/gr-collage/blob/main/images/collage.jpg)

### Inspiration (with additional manual editing)

![frame](https://github.com/dmmatson/gr-collage/blob/main/frame.png?raw=true)

# Based On

https://joshualoong.com/2019/02/05/Programmatically-Creating-a-500-Book-Cover-Collage/

# Disclaimer

This project is not affiliated with Goodreads, Amazon, or the Internet Archive.

I have no idea if this is against Goodreads' or Open Library's terms of service. Use at your own risk.
