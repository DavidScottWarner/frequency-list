# Frequency List

Frequency List counts every word and every two-word phrase in a corpus of documents. Use it to see which words and phrases come up often, so you can check whether a term list is missing any frequent vocabulary. It does not decide which words matter. It only counts. You make the decisions in the spreadsheet afterward.

It reads documents the same way Concordance does. It does not change them, and it does not change the metadata file or the term list.

## What you need

- Python 3. The python.org installer includes the window system this program uses.
- The libraries in `requirements.txt`. They are the same ones Concordance uses to read Word, PDF, and HTML files and to tell English from other languages, plus openpyxl to write the spreadsheet. There is no machine-learning or language-model package.

## Install

Open Terminal. Go into this folder. The quotes matter because the folder name has spaces.

```bash
cd "/path/to/Tool 5 - Frequency List"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

You only need to do these steps once. Leave the `.venv` folder where that command creates it.

## Start

From the same folder, with the environment still active:

```bash
python frequency_list.py
```

If you open a new Terminal window later, go into the folder again, run `source .venv/bin/activate`, and then run `python frequency_list.py`.

## The window

Choose the corpus folder and the metadata file. The metadata file is a CSV with a `file_path` column and an `organization` column. The `organization` column identifies the source of each document (for example, an organization, a participant, or a publication). Each row is one document. The file path is found the same way Concordance finds it: inside the corpus folder, beside the metadata file, or one folder up.

The term list is optional. It is a CSV with columns named `category`, `term`, `stem`, and `definition`, the same format Concordance uses. Leave it blank and the `in_term_list` column stays empty.

Choose an output folder outside the corpus folder. Each run creates a new dated folder there, with `frequency_list.xlsx` inside it.

Open results folder opens that dated folder in Finder. It stays greyed out until a run has finished.

English only starts ticked. When it is ticked, a document is included only when the same language detector Concordance uses names that document English. Documents in other languages, and documents that are too short or unclear to classify, are left out. Untick it to count every document that can be read.

The choices are remembered when you close the window. On a Mac they are saved in your Library folder, under Application Support, in a folder named Tool 5 Frequency List. They are not saved inside the corpus.

## What is counted

The program counts the same part of each document that Concordance searches: the title line and the body. Formatting marks and web addresses are removed first. Header lines such as the file address, the vote scores, the state, and the discussion link are not counted, including when a header value wraps onto the next line and when a file is only header lines with no blank line after them. That choice is set near the top of `frequency_list.py` (`HEADER_FIELDS` and `STRIP_FORMATTING`).

Everything is lowercased. Words are split the same way Concordance splits them for its context report.

These are left out:

- common words such as the, and, of, and to, using Concordance's English stopword list
- numbers
- URLs, email addresses, and blockchain addresses (anything starting with `0x` followed by hexadecimal characters)
- words shorter than 3 letters
- leftover markdown and formatting symbols

A two-word phrase is counted only when the two words sit next to each other in the same sentence. A pair is skipped when either word is a stopword, or when either word would not be counted on its own.

`TOP_WORDS` (500), `TOP_PHRASES` (300), `MIN_WORD_LENGTH` (3), and `MIN_SOURCES` (3) are at the top of `frequency_list.py`. Change those numbers there if you want a longer list or a different cutoff. `MIN_SOURCES` is the fewest sources an item must appear in before it can be listed.

## The spreadsheet

The Words sheet lists up to 500 words. The Phrases sheet lists up to 300 two-word phrases. A word or phrase is listed only when it appears in at least `MIN_SOURCES` different sources. That filter is applied first, and the lists are then filled with the items that pass. Both are sorted by how many documents the item appears in, highest first, and then by how many times it appears. The top row is frozen, and the columns can be filtered.

The columns, in order, are:

- `word_or_phrase`: the word or the two-word phrase, in lowercase.
- `total`: how many times it appears.
- `proposals`: how many documents it appears in.
- `sources`: how many different sources it appears in. The source comes from the `organization` column of the metadata, which identifies the source of each document (for example, an organization, a participant, or a publication). A blank source is not counted here.
- `top_source`: the source where it appears most often. If two sources tie, the one that comes first alphabetically is used.
- `top_source_share`: the percentage of `total` that comes from `top_source`. A value of 75.0 means 75 percent.
- `in_term_list`: filled in only when a term list was chosen. A word gets the category name when the word itself is a term, or when it starts with a stem. If several stems fit, the longest stem is used. A phrase gets the category name when it matches a term. Capital letters do not matter, and a hyphen is treated like a space. Otherwise the cell is blank.
- `decision`, `category`, and `note`: left blank for you to fill in.

Documents with a blank source still count toward `total` and `proposals`.

The Run settings sheet records the date and time, the corpus folder, the metadata file, the term list file or none, whether English only was ticked, how many documents were included, how many were left out as non-English, and how many words and phrases are listed. It also records the word-length cutoff, the `MIN_SOURCES` value, the list limits, how many files were missing, unreadable, or empty, and which part of each document was counted.
