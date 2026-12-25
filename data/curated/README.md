# Curated process documents

Some official pages render only with JavaScript, so the scraper gets no text
from them (see `config/sources.yaml`, `mode: curated`). For each such source,
add `<doc_id>.md` here, written **from the live page as seen in a browser**:

```markdown
---
source_url: <exactly the url in sources.yaml>
title: <page title>
reviewed_on: YYYY-MM-DD
---
## <section heading>
Plain sentences copied or closely paraphrased from the page. No advice, no
returns, no personal data, no links.
```

The normalizer rejects a file whose `source_url` does not match `sources.yaml`
or whose `reviewed_on` is missing. Re-check each file whenever the source page
changes. No curated documents are in use at the moment.
