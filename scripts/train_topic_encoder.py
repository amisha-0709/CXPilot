#!/usr/bin/env python3
"""Fine-tune a sentence encoder as the complaint-topic tagger, measure it, and publish it.

Training data: Claude-labelled sentences (scripts/label_topics.py --sentences). The encoder
(default BAAI/bge-small-en-v1.5) gets a linear head with one output per topic plus a
"reports any problem" output (an auxiliary target; the tagger does not gate on it), trained
with class-weighted binary cross-entropy. A passage gets a topic when any of its sentences does.

1. Evaluation (always): the passages are split by review as in scripts/evaluate_topics.py
   (40% held out). The model is trained on 80% of the remaining reviews; per-topic thresholds
   are count-calibrated on the other 20% (as many tagged passages as labelled); the held-out
   passages and the mock connector's planted ground truth give the reported numbers.
2. --final: the same recipe is trained on every labelled sentence. Its thresholds are set so
   that, on an unlabelled sample of workspace passages, each topic is tagged as often as the
   evaluated model tags it, which keeps topic rates count-calibrated without held-out labels.
   The encoder is pushed to a Hugging Face model repo (--push) and backend/intelligence/topic_model.json
   is written with the head, thresholds, pinned revision and the step-1 metrics.

    python scripts/train_topic_encoder.py                      # evaluate only (~15 min on 4 CPU cores)
    HF_TOKEN=hf_... python scripts/train_topic_encoder.py --final --push ammu0709/cxpilot-topic-tagger
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from backend.intelligence.aspects import TOPICS  # noqa: E402
from backend.intelligence.topic_tagger import EncoderScorer, TopicTagger  # noqa: E402

KEYS = [t.key for t in TOPICS]
MIN_POSITIVES = 8


def _h(s: str) -> int:
    return int(hashlib.md5(s.encode()).hexdigest(), 16)


def train(sentences, Y, base: str, epochs: int, lr: float, batch: int = 32, seed: int = 0):
    """Fine-tune ``base`` on (sentences, Y[:, topics + any]); returns (encoder, tokenizer, W, b)."""
    import torch
    from transformers import AutoModel, AutoTokenizer

    torch.manual_seed(seed)
    tok, enc = AutoTokenizer.from_pretrained(base), AutoModel.from_pretrained(base)
    head = torch.nn.Linear(enc.config.hidden_size, Y.shape[1])
    opt = torch.optim.AdamW([{"params": enc.parameters(), "lr": lr}, {"params": head.parameters(), "lr": 1e-3}],
                            weight_decay=0.01)
    Yt = torch.tensor(Y, dtype=torch.float32)
    pos = Yt.mean(0).clamp(min=1e-3)
    loss_fn = torch.nn.BCEWithLogitsLoss(pos_weight=((1 - pos) / pos).clamp(max=30.0))  # rare topics, capped
    steps = epochs * int(np.ceil(len(sentences) / batch))
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, s / (0.06 * steps)) * max(0.0, (steps - s) / steps))
    params = list(enc.parameters()) + list(head.parameters())
    enc.train()
    for ep in range(epochs):
        t0, total = time.time(), 0.0
        for k, idx in enumerate(np.array_split(np.random.default_rng(ep).permutation(len(sentences)),
                                               int(np.ceil(len(sentences) / batch)))):
            b = tok([sentences[i] for i in idx], padding=True, truncation=True, max_length=96, return_tensors="pt")
            h = enc(**b).last_hidden_state
            m = b["attention_mask"].unsqueeze(-1).float()
            loss = loss_fn(head((h * m).sum(1) / m.sum(1)), Yt[idx])
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            opt.step()
            sched.step()
            total += loss.item() * len(idx)
        print(f"  epoch {ep + 1}/{epochs}: loss {total / len(sentences):.3f} ({time.time() - t0:.0f}s)", flush=True)
    enc.eval()
    W, b = head.weight.detach().numpy()[: len(KEYS)], head.bias.detach().numpy()[: len(KEYS)]  # drop the "any" output
    return enc, tok, W, b


def as_tagger(enc, tok, W, b, version: str) -> TopicTagger:
    scorer = EncoderScorer("<in memory>", W, b)
    scorer._model, scorer._tok = enc, tok
    return TopicTagger(scorer, np.zeros(len(KEYS), dtype=np.float32), version, unit="sentence")


def count_threshold(scores: np.ndarray, k: int) -> float:
    return float(np.sort(scores)[::-1][k - 1]) if k > 0 else float("inf")


def unlabelled_sample(workspace: str, n: int, exclude: set) -> list[str]:
    from sqlalchemy import text as sql

    from backend.database.session import session_scope

    with session_scope() as s:
        rows = s.execute(sql(
            "select c.review_id, c.text from review_chunks c join reviews r using (workspace_id, review_id) "
            "where c.workspace_id = :ws and r.language = 'en' order by md5(c.review_id || c.chunk_index::text) limit :n"
        ), {"ws": workspace, "n": n + len(exclude)}).all()
    return [t for rid, t in rows if rid not in exclude][:n]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--labels", default="data/eval/topic_sentence_labels.jsonl")
    ap.add_argument("--base", default="BAAI/bge-small-en-v1.5")
    ap.add_argument("--epochs", type=int, default=5)
    ap.add_argument("--lr", type=float, default=5e-5)
    ap.add_argument("--workspace", default="demo")
    ap.add_argument("--rate-sample", type=int, default=20_000, help="unlabelled passages used to set --final thresholds")
    ap.add_argument("--final", action="store_true")
    ap.add_argument("--push", help="Hugging Face model repo for the --final encoder")
    ap.add_argument("--out", default="data/models/topic_encoder", help="where the --final encoder is saved locally")
    args = ap.parse_args()

    import torch
    torch.set_num_threads(max(1, torch.get_num_threads()))
    from evaluate_topics import mock_check, print_mock, report

    rows = [json.loads(line) for line in (ROOT / args.labels).open()]
    test = np.array([_h(r["review_id"]) % 5 < 2 for r in rows])  # same split as evaluate_topics.py
    val = ~test & np.array([_h("val|" + r["review_id"]) % 5 == 0 for r in rows])
    fit = ~test & ~val
    owner = np.array([i for i, r in enumerate(rows) for _ in r["sentences"]])
    sents = [s for r in rows for s in r["sentences"]]
    YS = np.array([[k in ts for k in KEYS] for r in rows for ts in r["sentence_topics"]], dtype=np.float32)
    YS = np.concatenate([YS, YS.any(1, keepdims=True)], 1)
    Yp = np.array([[any(k in ts for ts in r["sentence_topics"]) for k in KEYS] for r in rows], dtype=bool)
    texts = [r["text"] for r in rows]
    print(f"{len(rows)} passages / {len(sents)} sentences: train {fit.sum()}, threshold {val.sum()}, held out {test.sum()} passages")

    # 1. evaluation model
    sfit = fit[owner]
    enc, tok, W, b = train([s for s, f in zip(sents, sfit) if f], YS[sfit], args.base, args.epochs, args.lr)
    tagger = as_tagger(enc, tok, W, b, "eval")
    V = tagger.passage_scores([texts[i] for i in np.flatnonzero(val)], None)
    tagger.thresholds = np.array([count_threshold(V[:, j], int(Yp[val, j].sum())) if Yp[fit, j].sum() >= MIN_POSITIVES
                                  else np.inf for j in range(len(KEYS))], dtype=np.float32)
    P = tagger.passage_scores([texts[i] for i in np.flatnonzero(test)], None) >= tagger.thresholds
    metrics = report("FINE-TUNED ENCODER vs sentence-derived passage labels (held out)", P, Yp[test])
    rating = np.array([r.get("rating") or 0 for r in rows])
    hi = test & (rating >= 4)
    flagged = float((tagger.passage_scores([texts[i] for i in np.flatnonzero(hi)], None) >= tagger.thresholds).any(1).mean())
    print(f"  4-5 star held-out passages flagged {flagged:.1%} vs labelled {Yp[hi].any(1).mean():.1%}")
    mock = mock_check(tagger, None)
    print_mock("fine-tuned encoder", mock)
    if not args.final:
        return

    # 2. final model on all labels; thresholds matched to the evaluated model's tag rates
    sample = unlabelled_sample(args.workspace, args.rate_sample, {r["review_id"] for r in rows})
    rates = (tagger.passage_scores(sample, None) >= tagger.thresholds).sum(0)
    print(f"\nfinal model on all {len(sents)} sentences; thresholds matched on {len(sample)} unlabelled passages")
    enc, tok, W, b = train(sents, YS, args.base, args.epochs, args.lr)
    final = as_tagger(enc, tok, W, b, f"encoder-{args.base.split('/')[-1]}-e{args.epochs}-n{len(sents)}")
    U = final.passage_scores(sample, None)
    final.thresholds = np.array([count_threshold(U[:, j], int(rates[j])) if np.isfinite(tagger.thresholds[j])
                                 else np.inf for j in range(len(KEYS))], dtype=np.float32)
    out = ROOT / args.out
    enc.save_pretrained(out)
    tok.save_pretrained(out)
    repo, revision = str(out), None
    if args.push:
        from huggingface_hub import HfApi

        api = HfApi()
        api.create_repo(args.push, exist_ok=True)
        (out / "README.md").write_text(
            f"# CXPilot complaint-topic encoder\n\n`{args.base}` fine-tuned on {len(sents)} Claude-labelled review "
            "sentences (20 complaint topics). The classification head and thresholds live in the CXPilot repository "
            "(`backend/intelligence/topic_model.json`); this repository holds only the encoder.\n")
        revision = api.upload_folder(folder_path=str(out), repo_id=args.push, commit_message=final.version).oid
        repo = args.push
        print(f"pushed {repo}@{revision}")
    final.scorer.encoder, final.scorer.revision = repo, revision
    final.save(metrics={
        "labels": "silver: Claude-labelled sentences (scripts/label_topics.py --sentences)",
        "base_model": args.base, "epochs": args.epochs, "passages": len(rows), "sentences": len(sents),
        "evaluated_model": "metrics below: same recipe trained on 48% of labelled reviews, thresholds on 12%, measured on the held-out 40%",
        "held_out_test_passages": int(test.sum()), **metrics,
        "held_out_4_5_star_flagged": round(flagged, 3), "held_out_4_5_star_labelled": round(float(Yp[hi].any(1).mean()), 3),
        "mock_ground_truth": mock,
    })
    print(f"saved {final.version}")


if __name__ == "__main__":
    main()
