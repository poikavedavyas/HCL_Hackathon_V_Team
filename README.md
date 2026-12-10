# IT Ticket Assistant

- `frontend/` contains the Streamlit ticket form.
- `backend/embedding/` converts a title and description to a MiniLM vector.
- `backend/database/` contains the pgvector schema, CSV importer, and retrieval query.
- `dataset/` contains the 745 historical tickets and their precomputed vectors.

From the project folder, install the dependencies with `python -m pip install -r requirements.txt`.
Set `DATABASE_URL` to your PostgreSQL connection string, then run
`python -m backend.database.import_tickets`. The import is safe to rerun using the same IDs.

```python
from backend.database.search_tickets import search_tickets
from backend.embedding import embed_ticket

vector = embed_ticket("VPN login fails", "The VPN rejects my login after a password reset.")
matches = search_tickets(vector)
```

The CSV's category and subcategory values are provisional labels derived from ticket titles.

## Desktop database

To start this project's database and set the connection URL in a new PowerShell session:

```powershell
. .\backend\database\start_local.ps1
```

The server listens on loopback port 55432. Its files are in the project's .local-db/data directory.


## Run the ticket demo

Install the updated dependencies with `python -m pip install -r requirements.txt`.
In PowerShell, from the project folder:

```powershell
. .\backend\database\start_local.ps1
$env:GROQ_API_KEY = Read-Host 'Groq API key' -MaskInput
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Run the frontend in a second terminal from the same folder:

```powershell
python -m streamlit run frontend/app.py --server.address 127.0.0.1
```

FastAPI's interactive docs are at http://127.0.0.1:8000/docs. The form posts a title and
description to /api/tickets/analyze. FastAPI embeds them with the same MiniLM encoder used to
build the CSV, then retrieves up to three strong historical matches from PostgreSQL.
Set MINILM_MODEL_DIR to a local folder containing tokenizer.json and model.onnx for offline
startup. If unset, the pretrained files are obtained from the model repository.

With GROQ_API_KEY set, the new ticket and retrieved notes are sent to Groq to generate a
suggestion. Use synthetic or approved demo data. The API validates cited IDs and exact excerpts.
Without the key the demo still returns matching cases for human review. The initial cosine
cutoffs are 0.60 for category candidates and 0.70 for resolution evidence. No matching cases
means Needs review. This endpoint saves the analysis to `incoming_tickets` for review.

## Analyst review

FastAPI creates the review table at startup. Streamlit displays feedback and approval
controls alongside each analyzed ticket.

- `POST /api/tickets/{ticket_id}/feedback` records useful, incorrect, or unresolved
  feedback and an optional note.
- `POST /api/tickets/{ticket_id}/approve` accepts the confirmed category, subcategory,
  priority, and documented resolution. It copies the ticket and its embedding into
  `historical_tickets` and records the resolution timestamp in the same transaction.
  Repeating the same approval returns the existing historical ID.

Feedback and predictions stay outside historical search. Keep this demo on loopback.
Analyst authentication is needed before deploying the approval API on a shared network.
