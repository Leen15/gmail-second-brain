# Gmail Second Brain

Tools to turn a Gmail archive into a small set of durable personal facts, saved in [Hindsight](https://github.com/vectorize-io/hindsight).

Emails are **not** imported in bulk. Senders are filtered locally, only useful threads are downloaded, an LLM extracts the facts, and a script checks them before they are saved. You do not have to review every fact.

## What leaves your computer

- The scripts access Gmail **read-only** and write only to your data folder.
- When Codex reads the downloaded threads, their text is sent to OpenAI.
- Hindsight receives only the facts that pass the checks, not the emails. It processes them with the LLM and embeddings providers configured there.

The data folder contains emails and an access token. Keep it private, outside this repository and outside shared folders.

## 1. Gmail access (once)

1. Create a project on https://console.cloud.google.com/ and enable the **Gmail API**.
2. Configure the OAuth consent screen: type **External**, status **Testing**, with your address as a *test user*.
3. Create an OAuth client of type **Desktop app** and download its JSON file.
4. Prepare the data folder and the environment (Python 3.10 or later), from this repository:

```bash
mkdir -m 700 ~/gmail-second-brain-data
mv ~/Downloads/client_secret_*.json ~/gmail-second-brain-data/credentials.json

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python gmail_census.py --data ~/gmail-second-brain-data auth
```

The browser opens: sign in and authorize. In Testing status, Google expires the authorization after 7 days; when that happens, run `auth` again.

## 2. Census

```bash
python gmail_census.py --data ~/gmail-second-brain-data list-ids
python gmail_census.py --data ~/gmail-second-brain-data sample
python gmail_census.py --data ~/gmail-second-brain-data senders
```

- `list-ids` starts from 2004; use `--first-year 2010` to change it.
- `sample` reads sender, subject and preview of 300 messages per year. Rare senders can be missed: raise it with `--per-year 1000`, or use `--per-year 0` to read them all.
- If a command stops, run it again: it resumes. Run one command at a time, because Gmail limits the request rate.

## 3. Choose the senders

```bash
cp rules.example.json ~/gmail-second-brain-data/rules.json
python classify_senders.py --data ~/gmail-second-brain-data classify
```

Open `senders-classified.csv` in the data folder and look at the `decision` column:

| Value | Meaning |
|---|---|
| `keep` | read |
| `noise` | newsletters, notifications, advertising |
| `exclude` | out of scope, for example work operations |
| `ask` | you decide |

To change a decision, add a rule to `rules.json` and run `classify` again. The first matching rule wins. Do not edit the CSV, because it is rewritten every time. `ask` senders are not downloaded until you decide.

## 4. Download the selected threads

```bash
python classify_senders.py --data ~/gmail-second-brain-data select --threads 6
python dump_threads.py ~/gmail-second-brain-data ~/gmail-second-brain-data/selection-keep.tsv
```

Start small: `select --min 20 --max 60` takes only senders with an estimated 20 to 60 messages. You can also write a selection by hand, starting from `selection.example.tsv` (tab-separated columns).

The text goes to `review/threads/`, without quoted replies and signatures. Lines with passwords and IBANs are redacted, but the filter is not infallible.

To read the PDF attachments of a thread yourself (requires `brew install poppler`):

```bash
python fetch_attachments.py ~/gmail-second-brain-data <thread-id>
```

## 5. Define the tags

```bash
cp tags.example.json ~/gmail-second-brain-data/tags.json
```

Edit `people` and `projects` with your own, and adjust `topics` if needed. Do this **before** extracting facts: tags are hard to clean up afterwards.

Every fact gets these tags and no others:

| Tag | Rule |
|---|---|
| `source:gmail` | always |
| `import:gmail-biography` | always, identifies this import |
| `topic:<name>` | 1 to 3, from `tags.json` |
| `person:<name>` | only if listed in `tags.json` |
| `project:<name>` | only if listed in `tags.json` |

Guidelines:

- Lowercase kebab-case, in English, singular or plural as in the list.
- One name per concept: not both `tax` and `fiscal`, or `health` and `healthcare`.
- Add a topic only if you expect to search for it often. Details belong in the text, because search is semantic.
- Each fact is a separate document, since Hindsight applies a document's tags to all its memories.

Give the same list to every assistant that writes to your Hindsight, for example in its custom instructions:

> When saving to Hindsight, use only these tags: `topic:` family, relationships, home, … Use `project:` and `person:` only for the names in this list: … Do not create new tags without asking me. Write the content in <language>.

## 6. Extract and check the facts

Copy `prompts/extract-facts.md` to the data folder and fill in "About me", including the **language of the facts**. Use one language for the whole Hindsight bank, the one your other memories are written in: emails in other languages are translated. Only tags and slugs stay in English.

Then run Codex and the check:

```bash
codex exec --skip-git-repo-check --sandbox workspace-write \
  -C ~/gmail-second-brain-data - < ~/gmail-second-brain-data/extract-facts.md

python check_facts.py ~/gmail-second-brain-data
```

The check splits the facts in two files in `review/`:

- `facts-to-save.jsonl`: certain, not sensitive, with valid tags and existing source threads.
- `facts-held.md`: everything else, with the reason. These are not saved. Reading them is optional: to recover one, correct it in `facts.jsonl` and run the check again.

The script checks format, tags and sources. It cannot tell whether the LLM misunderstood an email, so take a quick look at the first batch.

## 7. Save to Hindsight

Connect Codex to your Hindsight once, with the URL of your bank:

```bash
codex mcp add hindsight --url https://<your-hindsight-host>/mcp/owner/
codex mcp login hindsight
```

Then start Codex in the data folder:

```bash
cp prompts/save-to-hindsight.md ~/gmail-second-brain-data/
codex -C ~/gmail-second-brain-data "Follow the instructions in save-to-hindsight.md"
```

Saved facts are recorded in `review/saved.txt`, so an interrupted run can be resumed. For the first run, ask for 10 facts only and look at the result in the Hindsight UI.

## 8. Clean up

When you are done, delete `review/threads/` and `review/attachments/` from the data folder and revoke the access at https://myaccount.google.com/permissions.

## License

[MIT](LICENSE)
