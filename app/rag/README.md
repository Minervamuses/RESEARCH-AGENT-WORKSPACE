# rag

`rag` keeps one search index per project and reads it back. It knows nothing
about the agent: the caller names the directories and supplies the model that
writes folder summaries. In the app this is the `/index` command
(`agent/project_index.py`).

## What an index is

One directory, `RAGConfig.persist_dir`, holding

- Chroma's files: the text chunks and their embeddings, and
- `index.json`: which version (SHA-256) of each file the store holds, each
  folder's tags and summary, and the settings the chunks were made with.

It can be deleted and rebuilt at any time; the project's files are the source.
The app uses `<historyDirectory>/index` for the opened project, and the chat
CLI a directory per folder under the state directory. Two projects never share
an index.

## Updating

```python
from rag import RAGConfig, apply_index, plan_index

config = RAGConfig(persist_dir="/path/to/index")
plan = plan_index(root, config)              # reads only
apply_index(plan, config, complete=ask_model)  # str -> str, one call per folder in plan.summarize
```

- `plan_index` lists added, changed and removed files, and the folders whose
  summary is missing or was written for a different set of files. Editing a
  file does not summarize its folder again.
- Text files listed in `rag/collect.py` are read, `.tex` and `.bib` included,
  up to 1 MB each. Hidden and generated directories, links, and empty or
  non-UTF-8 files are left out. PDF and Word files are not supported.
- A run that fails or is stopped keeps what it finished; the next one does the
  rest. Changing the embedding model or the chunk size rebuilds the store.
- Embeddings come from a local Ollama (`ollama pull bge-m3`). For a folder
  summary the model receives up to 20 file names and the first line of ten files.

## Reading

| Function | Tool | Returns |
|---|---|---|
| `search(query, k=5, folder_prefix, category, file_type, date_from, date_to)` | `rag_search` | the closest chunks (`Hit`) |
| `explore(category)` | `rag_explore` | folders, tags, categories, date range (`Inventory`) |
| `get_context(pid, chunk_id, window=1)` | `rag_get_context` | a chunk with up to three neighbours on each side; `None` for an unknown file |

`pid` is the file's path in the project. A folder's category is its first tag.
Dates (`YYYY-MM-DD`) refer to a `YYYYMMDD` folder in the path; a file outside
one never matches a date. All functions take `config=`; the dataclasses are in
`rag/types.py`.

`TOOL_SCHEMAS` and `dispatch(name, args, config=…)` offer the same three
functions as framework-neutral tools with JSON results.
