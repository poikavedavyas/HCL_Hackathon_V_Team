"""Build the historical ticket CSV or embed an individual incoming ticket."""

import argparse
import ast
import csv
import json
import re
from functools import lru_cache
from pathlib import Path

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
FIELDS = ("id", "title", "description", "category", "subcategory", "priority",
          "resolution", "embedding")

# The source contains no taxonomy. These ordered rules assign provisional labels.
TAXONOMY = (
    ("Security", "Endpoint protection", r"malware|phishing|ransomware|quarantine|crowdstrike|defender"),
    ("Security", "Device encryption", r"bitlocker|filevault|drive encryption"),
    ("Network", "VPN and remote access", r"\bvpn\b|globalprotect|anyconnect|forticlient|zscaler"),
    ("Endpoint", "Printing", r"\bprint(?:ing|er|server| spooler| jobs?)?\b"),
    ("Endpoint", "Device management and compliance", r"intune|noncompliant|device compliance|conditional access"),
    ("Account Access", "Multi-factor authentication", r"\bmfa\b|authenticator|\bduo\b|\b2fa\b"),
    ("Account Access", "Password and account lockout", r"password|lockout|account lock"),
    ("Email and Collaboration", "Email and calendar", r"outlook|mailbox|exchange|calendar|e-mail|\bemail\b"),
    ("Email and Collaboration", "Collaboration and file sharing", r"sharepoint|onedrive|\bteams\b|\bslack\b|\bzoom\b"),
    ("Account Access", "Sign-in and permissions", r"\bsso\b|okta|login|log.in|sign.in|access denied|permission|active directory"),
    ("Network", "Connectivity and DNS", r"\bdns\b|\bdhcp\b|wi.fi|wireless|network|firewall|ethernet|proxy|hostname"),
    ("Endpoint", "Device and peripherals", r"printer|dock|laptop|monitor|camera|headset|keyboard|battery|\busb\b"),
    ("Applications", "Integration and sync", r"integration|gateway|\bsync\b"),
    ("Applications", "Application or service issue", r"application|software|\bapp\b|service|crash|error|install|update"),
)


def read_exported_object(value):
    """Parse the CSV's Python-style literals and NumPy array representations."""
    class UnwrapArray(ast.NodeTransformer):
        def visit_Call(self, node):
            if (isinstance(node.func, ast.Name) and node.func.id == "array"
                    and len(node.args) == 1
                    and isinstance(node.args[0], (ast.List, ast.Tuple))
                    and len(node.keywords) == 1 and node.keywords[0].arg == "dtype"
                    and isinstance(node.keywords[0].value, ast.Name)
                    and node.keywords[0].value.id == "object"):
                return self.visit(node.args[0])
            raise ValueError("Unexpected expression in source CSV")

    return ast.literal_eval(UnwrapArray().visit(ast.parse(value, mode="eval")))


def map_ticket(row):
    ticket = read_exported_object(row["ticket"])
    resolution = read_exported_object(row["resolution"])
    title = ticket["submitted_title"].strip()
    category, subcategory = next(
        ((category, subcategory) for category, subcategory, pattern in TAXONOMY
         if re.search(pattern, title, re.IGNORECASE)),
        ("Other", "Needs review"),
    )
    return {
        "id": row["record_id"],
        "title": title,
        "description": ticket["submitted_description"].strip(),
        "category": category,
        "subcategory": subcategory,
        "priority": ticket["priority"],
        "resolution": "\n".join(resolution["steps"]),
    }


@lru_cache(maxsize=1)
def load_encoder(model_dir=None):
    import onnxruntime as ort
    from tokenizers import Tokenizer

    if model_dir is None:
        from huggingface_hub import hf_hub_download
        tokenizer_path = hf_hub_download(MODEL_ID, "tokenizer.json")
        model_path = hf_hub_download(MODEL_ID, "onnx/model.onnx")
    else:
        tokenizer_path = str(Path(model_dir) / "tokenizer.json")
        model_path = str(Path(model_dir) / "model.onnx")

    tokenizer = Tokenizer.from_file(tokenizer_path)
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    session = ort.InferenceSession(model_path, options, providers=["CPUExecutionProvider"])
    return tokenizer, session


def embed_tickets(tickets, model_dir=None):
    """Embed (title, description) pairs using mean pooling and L2 normalization."""
    import numpy as np

    tokenizer, session = load_encoder(model_dir)
    texts = [f"Title: {title.strip()}\nDescription: {description.strip()}"
             for title, description in tickets]
    tokens = tokenizer.encode_batch(texts)
    mask = np.asarray([token.attention_mask for token in tokens], dtype=np.int64)
    inputs = {
        "input_ids": np.asarray([token.ids for token in tokens], dtype=np.int64),
        "attention_mask": mask,
        "token_type_ids": np.asarray([token.type_ids for token in tokens], dtype=np.int64),
    }
    hidden = session.run(None, {field.name: inputs[field.name] for field in session.get_inputs()})[0]
    pooled = (hidden * mask[..., None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
    return (pooled / np.linalg.norm(pooled, axis=1, keepdims=True)).tolist()


def embed_ticket(title, description, model_dir=None):
    """Return a pgvector-compatible list of 384 floats for a new ticket."""
    return embed_tickets([(title, description)], model_dir)[0]


def build_csv(source, destination, model_dir=None):
    if source.resolve() == destination.resolve():
        raise ValueError("Source and destination must be different files")

    with source.open(encoding="utf-8-sig", newline="") as handle:
        tickets = [map_ticket(row) for row in csv.DictReader(handle) if row["status"] == "closed"]

    destination.parent.mkdir(parents=True, exist_ok=True)
    pending = destination.with_suffix(".csv.tmp")
    with pending.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for start in range(0, len(tickets), 24):
            batch = tickets[start:start + 24]
            vectors = embed_tickets([(row["title"], row["description"]) for row in batch], model_dir)
            for row, vector in zip(batch, vectors, strict=True):
                writer.writerow({**row, "embedding": json.dumps(vector, separators=(",", ":"))})
    pending.replace(destination)
    print(f"Wrote {len(tickets)} closed tickets to {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--model-dir", help="Optional local folder containing tokenizer.json and model.onnx")
    args = parser.parse_args()
    build_csv(args.source, args.destination, args.model_dir)
